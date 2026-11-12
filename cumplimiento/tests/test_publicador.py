import json
import uuid
from io import StringIO

from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from cumplimiento import restricciones
from cumplimiento.models import EventoOutbox
from cumplimiento.publicador import publicar_pendientes, reenviar

USUARIO = uuid.UUID('11111111-1111-4111-8111-111111111111')
ADMIN = uuid.UUID('22222222-2222-4222-8222-222222222222')


class CanalFalso:
    """Como un canal de pika con confirm_delivery: lanza si el broker no confirma."""

    def __init__(self, fallar_en: int | None = None):
        self.publicados = []
        self.fallar_en = fallar_en

    def basic_publish(self, exchange, routing_key, body, properties, mandatory):
        if self.fallar_en is not None and len(self.publicados) == self.fallar_en:
            raise RuntimeError('nack')
        self.publicados.append({
            'exchange': exchange, 'routing_key': routing_key, 'body': json.loads(body),
            'properties': properties, 'mandatory': mandatory,
        })


@override_settings(RABBITMQ_EXCHANGE='acciones.eventos')
class PublicadorTest(TestCase):
    def test_publica_en_acciones_eventos_con_el_tipo_como_clave_y_marca_publicado(self):
        r = restricciones.restringir(USUARIO, 'Volumen atípico', 6, ADMIN)
        canal = CanalFalso()

        self.assertEqual(publicar_pendientes(canal, 100), 1)

        [mensaje] = canal.publicados
        self.assertEqual(mensaje['exchange'], 'acciones.eventos')
        self.assertEqual(mensaje['routing_key'], 'UsuarioRestringido')
        self.assertTrue(mensaje['mandatory'])
        self.assertEqual(mensaje['properties'].message_id, str(r.evento_restriccion))
        self.assertEqual(mensaje['properties'].delivery_mode, 2)
        self.assertEqual(mensaje['properties'].content_type, 'application/json')
        self.assertEqual(mensaje['body']['eventId'], str(r.evento_restriccion))
        self.assertEqual(mensaje['body']['usuarioId'], str(USUARIO))
        self.assertIsNotNone(EventoOutbox.objects.get().publicado_en)

    def test_no_vuelve_a_publicar_lo_publicado(self):
        restricciones.restringir(USUARIO, 'Volumen atípico', 6, ADMIN)
        publicar_pendientes(CanalFalso(), 100)
        canal = CanalFalso()
        self.assertEqual(publicar_pendientes(canal, 100), 0)
        self.assertEqual(canal.publicados, [])

    def test_respeta_el_orden_y_el_lote(self):
        restricciones.restringir(USUARIO, 'Volumen atípico', 6, ADMIN)
        restricciones.levantar(USUARIO, None, ADMIN)
        canal = CanalFalso()

        self.assertEqual(publicar_pendientes(canal, 1), 1)
        self.assertEqual(publicar_pendientes(canal, 1), 1)

        self.assertEqual([m['routing_key'] for m in canal.publicados],
                         ['UsuarioRestringido', 'RestriccionLevantada'])

    def test_si_el_broker_falla_lo_anterior_queda_publicado_y_lo_demas_espera(self):
        restricciones.restringir(USUARIO, 'Volumen atípico', 6, ADMIN)
        hecho = restricciones.levantar(USUARIO, None, ADMIN)

        with self.assertRaises(RuntimeError):
            publicar_pendientes(CanalFalso(fallar_en=1), 100)

        pendientes = EventoOutbox.objects.filter(publicado_en__isnull=True)
        self.assertEqual([e.event_id for e in pendientes], [hecho.event_id])

    def test_reenviar_deja_pendiente_el_mismo_event_id(self):
        r = restricciones.restringir(USUARIO, 'Volumen atípico', 6, ADMIN)
        publicar_pendientes(CanalFalso(), 100)

        self.assertTrue(reenviar(r.evento_restriccion))
        canal = CanalFalso()
        publicar_pendientes(canal, 100)

        self.assertEqual(canal.publicados[0]['properties'].message_id, str(r.evento_restriccion))
        self.assertFalse(reenviar(uuid.uuid4()))


class ReenviarEventoComandoTest(TestCase):
    def test_reenvia(self):
        r = restricciones.restringir(USUARIO, 'Volumen atípico', 6, ADMIN)
        publicar_pendientes(CanalFalso(), 100)
        salida = StringIO()

        call_command('reenviar_evento', str(r.evento_restriccion), stdout=salida)

        self.assertIn(str(r.evento_restriccion), salida.getvalue())
        self.assertIsNone(EventoOutbox.objects.get().publicado_en)

    def test_errores(self):
        with self.assertRaisesMessage(CommandError, 'UUID'):
            call_command('reenviar_evento', 'no-es-uuid')
        with self.assertRaisesMessage(CommandError, 'No hay un evento'):
            call_command('reenviar_evento', str(uuid.uuid4()))

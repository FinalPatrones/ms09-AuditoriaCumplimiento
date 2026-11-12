import re
import uuid
from datetime import timedelta

from django.test import TestCase

from cumplimiento import restricciones
from cumplimiento.models import EventoOutbox, Restriccion
from cumplimiento.sobre import RESTRICCION_LEVANTADA, USUARIO_RESTRINGIDO

USUARIO = uuid.UUID('11111111-1111-4111-8111-111111111111')
ADMIN = uuid.UUID('22222222-2222-4222-8222-222222222222')
# Instant.parse de ms01: UTC con Z.
ISO_UTC = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$')


class RestringirTest(TestCase):
    def test_guarda_la_restriccion_y_encola_el_evento_en_la_misma_transaccion(self):
        r = restricciones.restringir(USUARIO, '  Volumen atípico en 10 minutos  ', 6, ADMIN)

        self.assertEqual(r.motivo, 'Volumen atípico en 10 minutos')
        self.assertEqual(r.horas, 6)
        self.assertEqual(r.vence_en - r.restringida_en, timedelta(hours=6))
        self.assertEqual(r.origen, Restriccion.Origen.MANUAL)
        self.assertTrue(r.vigente)
        evento = EventoOutbox.objects.get()
        self.assertEqual(evento.event_id, r.evento_restriccion)
        self.assertEqual(evento.tipo, USUARIO_RESTRINGIDO)
        self.assertIsNone(evento.publicado_en)

    def test_el_evento_es_el_sobre_plano_que_consume_ms01(self):
        r = restricciones.restringir(USUARIO, 'Volumen atípico', 2, ADMIN)
        sobre = EventoOutbox.objects.get().payload

        self.assertEqual(sobre['eventId'], str(r.evento_restriccion))
        self.assertEqual(sobre['tipo'], 'UsuarioRestringido')
        self.assertEqual(sobre['version'], 1)
        self.assertEqual(sobre['productor'], 'ms09')
        self.assertRegex(sobre['ocurridoEn'], ISO_UTC)
        self.assertEqual(sobre['usuarioId'], str(USUARIO))
        self.assertEqual(sobre['motivo'], 'Volumen atípico')
        self.assertEqual(sobre['horas'], 2)
        self.assertRegex(sobre['venceEn'], ISO_UTC)
        self.assertEqual(sobre['actorId'], str(ADMIN))
        self.assertNotIn('datos', sobre)

    def test_sin_actor_no_viaja_actor_id(self):
        restricciones.restringir(USUARIO, 'Regla de volumen', 2, None, origen=Restriccion.Origen.AUTOMATICA)
        sobre = EventoOutbox.objects.get().payload
        self.assertNotIn('actorId', sobre)
        self.assertEqual(sobre['origen'], 'AUTOMATICA')

    def test_valida_horas_de_2_a_24(self):
        for horas in (1, 25, 0, '6', 6.5, True, None):
            with self.subTest(horas=horas), self.assertRaises(restricciones.DatosInvalidos) as ctx:
                restricciones.restringir(USUARIO, 'Volumen atípico', horas, ADMIN)
            self.assertIn('horas', ctx.exception.campos)
        for horas in (2, 24):
            with self.subTest(horas=horas):
                restricciones.restringir(uuid.uuid4(), 'Volumen atípico', horas, ADMIN)

    def test_motivo_obligatorio_de_5_a_300(self):
        for motivo in (None, '', '    ', 'abc', 'x' * 301, 42):
            with self.subTest(motivo=motivo), self.assertRaises(restricciones.DatosInvalidos) as ctx:
                restricciones.restringir(USUARIO, motivo, 6, ADMIN)
            self.assertIn('motivo', ctx.exception.campos)
        self.assertFalse(EventoOutbox.objects.exists())

    def test_una_sola_vigente_por_usuario(self):
        primera = restricciones.restringir(USUARIO, 'Volumen atípico', 6, ADMIN)
        with self.assertRaises(restricciones.YaRestringido) as ctx:
            restricciones.restringir(USUARIO, 'Otra vez', 6, ADMIN)
        self.assertEqual(ctx.exception.restriccion.id, primera.id)
        self.assertEqual(EventoOutbox.objects.count(), 1)

    def test_insert_concurrente_se_reporta_como_ya_restringido(self):
        otra = restricciones.restringir(USUARIO, 'Volumen atípico', 6, ADMIN)
        original = restricciones.vigente
        llamadas = []

        def vigente_que_no_ve_la_otra(usuario_id):
            llamadas.append(usuario_id)
            # La primera consulta (dentro de la transacción) no ve la otra restricción.
            return None if len(llamadas) == 1 else original(usuario_id)

        restricciones.vigente = vigente_que_no_ve_la_otra
        try:
            with self.assertRaises(restricciones.YaRestringido) as ctx:
                restricciones.restringir(USUARIO, 'Concurrente', 6, ADMIN)
        finally:
            restricciones.vigente = original
        self.assertEqual(ctx.exception.restriccion.id, otra.id)
        self.assertEqual(EventoOutbox.objects.count(), 1)


class LevantarTest(TestCase):
    def test_cierra_la_vigente_y_encola_restriccion_levantada(self):
        r = restricciones.restringir(USUARIO, 'Volumen atípico', 6, ADMIN)

        hecho = restricciones.levantar(USUARIO, 'Investigación cerrada sin hallazgos', ADMIN)

        r.refresh_from_db()
        self.assertFalse(r.vigente)
        self.assertEqual(r.levantada_por, ADMIN)
        self.assertEqual(r.motivo_levantamiento, 'Investigación cerrada sin hallazgos')
        self.assertEqual(r.evento_levantamiento, hecho.event_id)
        self.assertEqual(hecho.restriccion.id, r.id)
        sobre = EventoOutbox.objects.get(event_id=hecho.event_id).payload
        self.assertEqual(sobre['tipo'], RESTRICCION_LEVANTADA)
        self.assertEqual(sobre['usuarioId'], str(USUARIO))
        self.assertEqual(sobre['motivo'], 'Investigación cerrada sin hallazgos')
        self.assertRegex(sobre['ocurridoEn'], ISO_UTC)
        self.assertIsNone(restricciones.vigente(USUARIO))

    def test_motivo_opcional_no_viaja_si_falta(self):
        restricciones.restringir(USUARIO, 'Volumen atípico', 6, ADMIN)
        hecho = restricciones.levantar(USUARIO, None, ADMIN)
        sobre = EventoOutbox.objects.get(event_id=hecho.event_id).payload
        self.assertNotIn('motivo', sobre)

    def test_motivo_si_viene_se_valida(self):
        with self.assertRaises(restricciones.DatosInvalidos):
            restricciones.levantar(USUARIO, 'ab', ADMIN)

    def test_sin_restriccion_en_ms09_publica_igual(self):
        # Pudo restringirlo el administrador directo en ms01: ms01 decide si aplica.
        hecho = restricciones.levantar(USUARIO, '', ADMIN)
        self.assertIsNone(hecho.restriccion)
        self.assertTrue(EventoOutbox.objects.filter(event_id=hecho.event_id).exists())

    def test_despues_de_levantar_se_puede_restringir_otra_vez(self):
        restricciones.restringir(USUARIO, 'Volumen atípico', 6, ADMIN)
        restricciones.levantar(USUARIO, None, ADMIN)
        restricciones.restringir(USUARIO, 'Reincidencia', 24, ADMIN)
        self.assertEqual(Restriccion.objects.filter(usuario_id=USUARIO).count(), 2)
        self.assertEqual(restricciones.vigente(USUARIO).motivo, 'Reincidencia')

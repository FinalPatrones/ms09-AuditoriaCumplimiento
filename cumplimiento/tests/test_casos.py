"""Casos de fraude (S7-08, AUD-312): apertura automática y manual, vinculación,
confirmación (usuario fraudulento, restricción sin vencimiento), descarte, historial y
eventos ``CasoFraudeActualizado``."""

import uuid
from datetime import timedelta
from unittest import mock

from django.test import TestCase

from cumplimiento import casos, deteccion, restricciones
from cumplimiento.models import AccionCaso, Anomalia, CasoFraude, EventoOutbox, Restriccion

from .test_deteccion import T0, USUARIO, configurar, orden

OFICIAL = uuid.UUID('33333333-3333-4333-8333-333333333333')
Estado = CasoFraude.Estado


def anomalia(usuario=USUARIO, minutos=0, regla='ORDEN_MONTO_ELEVADO'):
    momento = T0 + timedelta(minutes=minutos)
    return Anomalia.objects.create(
        usuario_id=usuario, regla=regla, detectada_en=momento, ventana_desde=momento, ventana_hasta=momento,
        explicacion='Creó una orden por 30,000.00 USD', evento_origen=uuid.uuid4(), evento_anomalia=uuid.uuid4())


def eventos(tipo='CasoFraudeActualizado'):
    return [e.payload for e in EventoOutbox.objects.filter(tipo=tipo).order_by('creado_en')]


@mock.patch('cumplimiento.casos.cedula_de', return_value='1012345678')
class AperturaAutomaticaTests(TestCase):
    def test_una_anomalia_sin_restriccion_no_abre_caso(self, _cedula):
        configurar('RAFAGA_ORDENES', activa=False)
        deteccion.procesar(orden(0, montoEstimado='30000'))
        self.assertEqual(CasoFraude.objects.count(), 0)

    def test_la_segunda_anomalia_abre_el_caso_con_las_dos(self, _cedula):
        configurar('RAFAGA_ORDENES', activa=False)
        deteccion.procesar(orden(0, montoEstimado='30000'))
        deteccion.procesar(orden(5, montoEstimado='40000'))
        caso = CasoFraude.objects.get()
        self.assertEqual((caso.origen, caso.estado, caso.numero, caso.numero_documento),
                         ('AUTOMATICO', 'ABIERTO', 1, '1012345678'))
        self.assertEqual(caso.anomalias.count(), 2)
        self.assertIn('2 anomalías en 7 días', caso.resumen)
        # La tercera se vincula al caso activo.
        deteccion.procesar(orden(9, montoEstimado='50000'))
        self.assertEqual(caso.anomalias.count(), 3)
        self.assertEqual(list(caso.acciones.values_list('tipo', flat=True)), ['APERTURA', 'ANOMALIA_VINCULADA'])
        publicado = eventos()[0]
        self.assertEqual((publicado['accion'], publicado['numero'], publicado['numeroDocumento']),
                         ('APERTURA', 1, '1012345678'))
        self.assertFalse(publicado['fraudulento'])

    def test_una_rafaga_que_restringe_abre_el_caso(self, _cedula):
        configurar('VOLUMEN_ATIPICO', activa=False)
        for i in range(10):
            deteccion.procesar(orden(i * 0.5))
        caso = CasoFraude.objects.get()
        self.assertIn('la regla restringió al usuario', caso.resumen)
        self.assertEqual(caso.restriccion.origen, Restriccion.Origen.AUTOMATICA)
        self.assertTrue(eventos()[0]['restringido'])


@mock.patch('cumplimiento.casos.cedula_de', return_value='')
class GestionTests(TestCase):
    def setUp(self):
        self.anomalia = anomalia()

    def abrir(self):
        return casos.abrir(uuid.UUID(USUARIO), 'Órdenes muy grandes', OFICIAL, {'OFICIAL_CUMPLIMIENTO'},
                           [self.anomalia])

    def test_abrir_a_mano_y_no_dos_activos(self, _cedula):
        caso = self.abrir()
        self.assertEqual((caso.origen, caso.abierto_por), ('MANUAL', OFICIAL))
        accion = caso.acciones.get()
        self.assertEqual((accion.tipo, accion.actor_roles, accion.estado_nuevo),
                         ('APERTURA', 'OFICIAL_CUMPLIMIENTO', 'ABIERTO'))
        with self.assertRaises(casos.CasoActivoExiste):
            self.abrir()
        with self.assertRaises(casos.DatosInvalidos):
            casos.abrir(uuid.uuid4(), 'x', OFICIAL)

    def test_confirmar_marca_fraudulento_y_restringe_sin_vencimiento(self, _cedula):
        caso = self.abrir()
        casos.cambiar_estado(caso, 'EN_INVESTIGACION', '', OFICIAL)
        caso = casos.cambiar_estado(caso, 'CONFIRMADO', 'Lavado comprobado', OFICIAL, {'OFICIAL_CUMPLIMIENTO'})
        self.assertEqual(caso.estado, Estado.CONFIRMADO)
        self.assertIsNotNone(caso.cerrado_en)
        r = caso.restriccion
        self.assertEqual((r.origen, r.horas, r.vence_en, r.vigente), ('FRAUDE', None, None, True))
        self.assertEqual(casos.fraudulento(uuid.UUID(USUARIO)), caso)
        self.anomalia.refresh_from_db()
        self.assertEqual(self.anomalia.estado, Anomalia.Estado.CONFIRMADA)
        restringido = eventos('UsuarioRestringido')[-1]
        self.assertNotIn('venceEn', restringido)
        self.assertEqual(restringido['origen'], 'FRAUDE')
        self.assertIn('Fraude confirmado (caso 1): Lavado comprobado', restringido['motivo'])
        self.assertTrue(eventos()[-1]['fraudulento'])

    def test_confirmar_convierte_la_restriccion_automatica(self, _cedula):
        previa = restricciones.restringir(uuid.UUID(USUARIO), 'Automática', 4, None,
                                          origen=Restriccion.Origen.AUTOMATICA)
        caso = casos.cambiar_estado(self.abrir(), 'CONFIRMADO', 'Confirmado', OFICIAL)
        self.assertEqual(caso.restriccion.id, previa.id)
        self.assertEqual(Restriccion.objects.count(), 1)
        self.assertIsNone(caso.restriccion.vence_en)

    def test_descartar_un_confirmado_levanta_la_restriccion(self, _cedula):
        caso = casos.cambiar_estado(self.abrir(), 'CONFIRMADO', 'Confirmado', OFICIAL)
        caso = casos.cambiar_estado(caso, 'DESCARTADO', 'Era un error', OFICIAL)
        caso.restriccion.refresh_from_db()
        self.assertFalse(caso.restriccion.vigente)
        self.assertEqual(len(eventos('RestriccionLevantada')), 1)
        self.assertIsNone(casos.fraudulento(uuid.UUID(USUARIO)))

    def test_descartar_abierto_descarta_las_anomalias_sin_revisar(self, _cedula):
        casos.cambiar_estado(self.abrir(), 'DESCARTADO', 'Cliente institucional', OFICIAL)
        self.anomalia.refresh_from_db()
        self.assertEqual(self.anomalia.estado, Anomalia.Estado.DESCARTADA)
        self.assertEqual(eventos('RestriccionLevantada'), [])

    def test_transiciones_y_validaciones(self, _cedula):
        caso = self.abrir()
        with self.assertRaises(casos.DatosInvalidos):
            casos.cambiar_estado(caso, 'CONFIRMADO', '', OFICIAL)  # cerrar pide nota
        with self.assertRaises(casos.DatosInvalidos):
            casos.cambiar_estado(caso, 'OTRO', 'nota larga', OFICIAL)
        with self.assertRaises(casos.TransicionInvalida):
            casos.cambiar_estado(caso, 'ABIERTO', 'nota larga', OFICIAL)
        caso = casos.cambiar_estado(caso, 'DESCARTADO', 'Sin fraude', OFICIAL)
        # Reabrir solo si no hay otro activo.
        otro = casos.abrir(uuid.UUID(USUARIO), 'Otro caso del usuario', OFICIAL)
        with self.assertRaises(casos.CasoActivoExiste):
            casos.cambiar_estado(caso, 'EN_INVESTIGACION', '', OFICIAL)
        casos.cambiar_estado(otro, 'DESCARTADO', 'Sin fraude', OFICIAL)
        self.assertEqual(casos.cambiar_estado(caso, 'EN_INVESTIGACION', '', OFICIAL).estado, 'EN_INVESTIGACION')

    def test_notas_y_vincular_quedan_en_el_historial(self, _cedula):
        caso = self.abrir()
        casos.anotar(caso, 'Llamar al usuario', OFICIAL)
        with self.assertRaises(casos.DatosInvalidos):
            casos.anotar(caso, '  ', OFICIAL)
        otra = anomalia(minutos=5)
        self.assertTrue(casos.vincular(caso, otra, OFICIAL))
        self.assertFalse(casos.vincular(caso, otra, OFICIAL))
        tipos = list(caso.acciones.values_list('tipo', flat=True))
        self.assertEqual(tipos, ['APERTURA', 'NOTA', 'ANOMALIA_VINCULADA'])
        self.assertEqual(AccionCaso.objects.filter(evento__in=[uuid.UUID(e['eventId']) for e in eventos()]).count(), 3)


class CedulaTests(TestCase):
    def test_lee_la_cedula_de_la_cadena(self):
        almacen = mock.Mock()
        almacen.buscar.return_value = [{'evento': {'nombre': 'x'}},
                                       {'evento': {'identificacion': {'numeroDocumento': '1012345678'}}}]
        with mock.patch('auditoria.almacen.AlmacenAuditoria.desde_settings', return_value=almacen):
            self.assertEqual(casos.cedula_de(uuid.UUID(USUARIO)), '1012345678')
        almacen.buscar.return_value = []
        with mock.patch('auditoria.almacen.AlmacenAuditoria.desde_settings', return_value=almacen):
            self.assertEqual(casos.cedula_de(uuid.UUID(USUARIO)), '')

    def test_sin_db06_no_falla(self):
        with mock.patch('auditoria.almacen.AlmacenAuditoria.desde_settings', side_effect=ConnectionError):
            self.assertEqual(casos.cedula_de(uuid.UUID(USUARIO)), '')

    def test_resolutor_cachea_por_usuario(self):
        with mock.patch('cumplimiento.casos.cedula_de', return_value='1012345678') as cedula_de:
            resolutor = casos.ResolutorCedulas()
            self.assertEqual(resolutor.cedula(uuid.UUID(USUARIO)), '1012345678')
            self.assertEqual(resolutor.cedula(uuid.UUID(USUARIO)), '1012345678')
        cedula_de.assert_called_once_with(uuid.UUID(USUARIO))

    def test_usuarios_con_cedula_traduce_desde_la_cadena(self):
        otro = '22222222-2222-4222-8222-222222222222'
        almacen = mock.Mock()
        almacen.buscar.return_value = [
            {'usuarioId': USUARIO, 'evento': {'identificacion': {'numeroDocumento': '1012345678'}}},
            {'usuarioId': otro, 'evento': {'identificacion': {'numeroDocumento': '9999'}}},
            # Repetido: no se duplica el usuario en el resultado.
            {'usuarioId': USUARIO, 'evento': {'identificacion': {'numeroDocumento': '1012345678'}}},
        ]
        with mock.patch('auditoria.almacen.AlmacenAuditoria.desde_settings', return_value=almacen):
            self.assertEqual(casos.usuarios_con_cedula('1012345678'), [uuid.UUID(USUARIO)])
            self.assertEqual(casos.usuarios_con_cedula('9999'), [uuid.UUID(otro)])
            self.assertEqual(casos.usuarios_con_cedula('0000'), [])
        # Cédula vacía o db06 caído: lista vacía, sin tocar/estallar.
        self.assertEqual(casos.usuarios_con_cedula(''), [])
        with mock.patch('auditoria.almacen.AlmacenAuditoria.desde_settings', side_effect=ConnectionError):
            self.assertEqual(casos.usuarios_con_cedula('1012345678'), [])

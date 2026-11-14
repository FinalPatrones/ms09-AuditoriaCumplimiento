"""Filtros de /auditoria/eventos, traza de una orden y permisos por rol (S6-06, AUD-172)."""

from unittest import mock

from django.test import SimpleTestCase

from auditoria.almacen import FiltroAuditoria, estado_de, mercado_de
from auditoria.consumidor import Consumidor
from auditoria.privacidad import OCULTO, enmascarar, es_personal
from auditoria.registro import Registrador

from .apoyo import AlmacenMemoria, CanalFalso, Metodo, cuerpo, sobre

OFICIAL = {'HTTP_X_USUARIO_ID': 'u-1', 'HTTP_X_USUARIO_ROLES': 'OFICIAL_CUMPLIMIENTO'}
ADMIN = {'HTTP_X_USUARIO_ID': 'u-2', 'HTTP_X_USUARIO_ROLES': 'ADMINISTRADOR'}
INVERSIONISTA = {'HTTP_X_USUARIO_ID': 'u-3', 'HTTP_X_USUARIO_ROLES': 'INVERSIONISTA'}

ANA = '11111111-1111-4111-8111-111111111111'
LUIS = '22222222-2222-4222-8222-222222222222'
ORDEN_A = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
ORDEN_B = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'


class ConEventos(SimpleTestCase):
    def setUp(self):
        self.almacen = AlmacenMemoria()
        consumidor = Consumidor(Registrador(self.almacen), espera_error=0)
        eventos = [
            sobre('UsuarioRegistrado', minutos=0, productor='ms01', usuarioId=ANA, correo='ana@ejemplo.com',
                  nombre='Ana', telefono='+573000000000'),
            sobre('MercadoCerrado', minutos=1, productor='ms02', mercadoCodigo='NASDAQ'),
            sobre('OrdenCreada', minutos=2, ordenId=ORDEN_A, usuarioId=ANA, ticker='AAPL', mercadoCodigo='NASDAQ',
                  encolada=True),
            sobre('OrdenEstadoCambiado', minutos=2, ordenId=ORDEN_A, usuarioId=ANA, ticker='AAPL',
                  estadoAnterior=None, estadoNuevo='PENDIENTE'),
            sobre('MercadoAbierto', minutos=3, productor='ms02', mercadoCodigo='NASDAQ'),
            sobre('MercadoAbierto', minutos=3, productor='ms02', mercadoCodigo='NYSE'),
            sobre('OrdenEjecutada', minutos=4, productor='ms05', ordenId=ORDEN_A, usuarioId=ANA, ticker='AAPL',
                  precioEjecucion='229.40'),
            sobre('OrdenCreada', minutos=60 * 24, ordenId=ORDEN_B, usuarioId=LUIS, ticker='MSFT'),
            sobre('OrdenCancelada', minutos=60 * 24 + 5, ordenId=ORDEN_B, usuarioId=LUIS, ticker='MSFT',
                  motivo='VENCIMIENTO'),
        ]
        for i, evento in enumerate(eventos):
            consumidor.procesar(CanalFalso(), Metodo(i), None, cuerpo(evento))
        parche = mock.patch('auditoria.views.almacen', return_value=self.almacen)
        parche.start()
        self.addCleanup(parche.stop)

    def secuencias(self, consulta, cabeceras=None):
        respuesta = self.client.get(f'/auditoria/eventos?{consulta}', **(cabeceras or OFICIAL))
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        return [e['secuencia'] for e in respuesta.json()['eventos']]


class FiltrosTests(ConEventos):
    def test_por_usuario_ticker_tipo_y_orden(self):
        self.assertEqual(self.secuencias(f'usuario={LUIS}'), [9, 8])
        self.assertEqual(self.secuencias('ticker=aapl'), [7, 4, 3])
        self.assertEqual(self.secuencias('tipo=MercadoAbierto,MercadoCerrado'), [6, 5, 2])
        self.assertEqual(self.secuencias(f'orden={ORDEN_A}&tipo=OrdenEjecutada'), [7])

    def test_por_estado_de_la_orden(self):
        self.assertEqual(self.secuencias('estado=pendiente'), [8, 4, 3])
        self.assertEqual(self.secuencias('estado=EXPIRADA'), [9])
        self.assertEqual(self.secuencias('estado=EJECUTADA'), [7])

    def test_por_periodo(self):
        # INICIO es 2026-11-10 15:00 UTC; las órdenes de LUIS son del día siguiente.
        self.assertEqual(self.secuencias('desde=2026-11-11'), [9, 8])
        self.assertEqual(self.secuencias('hasta=2026-11-10'), [7, 6, 5, 4, 3, 2, 1])
        self.assertEqual(self.secuencias('desde=2026-11-10T15:02:00Z&hasta=2026-11-10T15:03:00Z'), [4, 3])

    def test_filtros_y_paginacion_juntos(self):
        primera = self.client.get('/auditoria/eventos?ticker=AAPL&limite=2', **OFICIAL).json()
        self.assertEqual([e['secuencia'] for e in primera['eventos']], [7, 4])
        self.assertEqual(primera['siguiente'], 4)
        self.assertEqual(self.secuencias('ticker=AAPL&limite=2&antes=4'), [3])

    def test_filtros_invalidos(self):
        casos = {
            'usuario=no-es-uuid': 'usuario',
            'orden=123': 'orden',
            'ticker=$$$': 'ticker',
            'estado=en revision': 'estado',
            'desde=ayer': 'desde',
            'hasta=2026-11-10T15:00:00': 'hasta',
            'tipo=Orden-Creada': 'tipo',
            'tipo=' + ','.join(f'T{i}x' for i in range(11)): 'tipo',
            'desde=2026-11-12&hasta=2026-11-11': 'hasta',
        }
        for consulta, campo in casos.items():
            with self.subTest(consulta):
                respuesta = self.client.get(f'/auditoria/eventos?{consulta}', **OFICIAL)
                self.assertEqual(respuesta.status_code, 400)
                self.assertEqual(respuesta.json()['error'], 'PARAMETRO_INVALIDO')
                self.assertIn(campo, respuesta.json()['campos'])


class PermisosTests(ConEventos):
    def test_inversionista_no_entra(self):
        self.assertEqual(self.client.get('/auditoria/eventos', **INVERSIONISTA).status_code, 403)
        self.assertEqual(self.client.get(f'/auditoria/ordenes/{ORDEN_A}/traza', **INVERSIONISTA).status_code, 403)

    def test_oficial_ve_datos_personales_completos(self):
        datos = self.client.get(f'/auditoria/eventos?usuario={ANA}&tipo=UsuarioRegistrado', **OFICIAL).json()
        self.assertTrue(datos['datosCompletos'])
        self.assertEqual(datos['eventos'][0]['evento']['correo'], 'ana@ejemplo.com')

    def test_administrador_ve_datos_personales_enmascarados(self):
        datos = self.client.get(f'/auditoria/eventos?usuario={ANA}&tipo=UsuarioRegistrado', **ADMIN).json()
        self.assertFalse(datos['datosCompletos'])
        evento = datos['eventos'][0]['evento']
        self.assertEqual((evento['correo'], evento['nombre'], evento['telefono']), (OCULTO, OCULTO, OCULTO))
        self.assertEqual(datos['eventos'][0]['usuarioId'], ANA)
        self.assertEqual(evento['usuarioId'], ANA)


class TrazaVistaTests(ConEventos):
    def test_traza_de_la_orden_con_condiciones_de_mercado(self):
        respuesta = self.client.get(f'/auditoria/ordenes/{ORDEN_A}/traza', **OFICIAL)
        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()
        self.assertEqual([e['etapa'] for e in datos['etapas']], ['CREACION', 'VALIDACION', 'EJECUCION'])
        self.assertEqual(datos['estadoActual'], 'EJECUTADA')
        self.assertEqual([e['secuencia'] for e in datos['eventos']], [3, 4, 7])
        # Solo el mercado de la orden (NASDAQ) dentro de su ventana; el NYSE no entra.
        self.assertEqual([(c['tipo'], c['detalle']['mercadoCodigo']) for c in datos['condicionesMercado']],
                         [('MercadoAbierto', 'NASDAQ')])
        self.assertTrue(datos['datosCompletos'])

    def test_orden_sin_eventos_responde_404(self):
        respuesta = self.client.get('/auditoria/ordenes/cccccccc-cccc-4ccc-8ccc-cccccccccccc/traza', **OFICIAL)
        self.assertEqual(respuesta.status_code, 404)
        self.assertEqual(respuesta.json()['error'], 'ORDEN_SIN_EVENTOS')

    def test_id_que_no_es_uuid_no_existe(self):
        self.assertEqual(self.client.get('/auditoria/ordenes/123/traza', **OFICIAL).status_code, 404)

    def test_orden_sin_mercado_no_busca_condiciones(self):
        with mock.patch.object(self.almacen, 'de_mercado') as de_mercado:
            datos = self.client.get(f'/auditoria/ordenes/{ORDEN_B}/traza', **ADMIN).json()
        de_mercado.assert_not_called()
        self.assertEqual(datos['estadoActual'], 'EXPIRADA')
        self.assertFalse(datos['datosCompletos'])


class FuncionesTests(SimpleTestCase):
    def test_estado_de(self):
        self.assertEqual(estado_de({'tipo': 'OrdenEstadoCambiado', 'evento': {'estadoNuevo': 'ENVIADA'}}), 'ENVIADA')
        self.assertEqual(estado_de({'tipo': 'OrdenEjecutada', 'evento': {}}), 'EJECUTADA')
        self.assertEqual(estado_de({'tipo': 'OrdenX', 'evento': {'tipo': 'OrdenX', 'estado': 'DETENIDA'}}),
                         'DETENIDA')
        self.assertIsNone(estado_de({'tipo': 'SaldoActualizado', 'evento': {'estado': 'X'}}))
        self.assertIsNone(estado_de({'tipo': 'SaldoActualizado'}))

    def test_mercado_de(self):
        self.assertEqual(mercado_de({'evento': {'mercadoCodigo': 'nasdaq'}}), 'NASDAQ')
        self.assertEqual(mercado_de({'evento': {'mercado': 'NYSE'}}), 'NYSE')
        self.assertIsNone(mercado_de({'evento': {'mercado': {'codigo': 'NYSE'}}}))
        self.assertIsNone(mercado_de({}))

    def test_filtro_vacio_es_match_all(self):
        self.assertEqual(FiltroAuditoria().consulta(), {'match_all': {}})

    def test_enmascarar(self):
        self.assertTrue(es_personal('numero_documento'))
        self.assertFalse(es_personal('usuarioId'))
        original = {'correo': 'a@b.co', 'datos': [{'Telefono': '1', 'ticker': 'AAPL'}], 'nombre': None}
        self.assertEqual(enmascarar(original),
                         {'correo': OCULTO, 'datos': [{'Telefono': OCULTO, 'ticker': 'AAPL'}], 'nombre': None})
        self.assertEqual(original['correo'], 'a@b.co')

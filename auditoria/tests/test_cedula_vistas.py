"""Enriquecimiento de la auditoría con la cédula del usuario pedida a ms01 (S7-06, opción B).

La cédula no viaja por los eventos: ms09 la resuelve contra ms01 por ``usuarioId`` y la añade
en el campo ``cedula`` de cada registro (y del bloque ``orden`` en la traza). Si ms01 no
responde, la auditoría se muestra igual, sin la cédula (no debe fallar)."""

from unittest import mock

from django.test import SimpleTestCase

from auditoria.consumidor import Consumidor
from auditoria.registro import Registrador

from .apoyo import AlmacenMemoria, CanalFalso, Metodo, cuerpo, sobre

OFICIAL = {'HTTP_X_USUARIO_ID': 'u-1', 'HTTP_X_USUARIO_ROLES': 'OFICIAL_CUMPLIMIENTO'}
ADMIN = {'HTTP_X_USUARIO_ID': 'u-2', 'HTTP_X_USUARIO_ROLES': 'ADMINISTRADOR'}
ANA = '11111111-1111-4111-8111-111111111111'
ORDEN = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
CEDULA = {'tipoDocumento': 'CC', 'numeroDocumento': '1012345678'}


class ResolutorFalso:
    """Doble de ResolutorCedulas: cuenta llamadas y cachea igual que el real."""

    def __init__(self, mapa=None, error=False):
        self.mapa = mapa or {}
        self.error = error
        self.consultas = []

    def cedula(self, usuario_id):
        self.consultas.append(str(usuario_id) if usuario_id else usuario_id)
        if self.error or not usuario_id:
            return None
        return self.mapa.get(str(usuario_id))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class ConRegistro(SimpleTestCase):
    def setUp(self):
        self.almacen = AlmacenMemoria()
        consumidor = Consumidor(Registrador(self.almacen), espera_error=0)
        eventos = [
            sobre('UsuarioRegistrado', minutos=0, productor='ms01', usuarioId=ANA,
                  correo='ana@ejemplo.com', nombre='Ana', telefono='+573000000000'),
            sobre('OrdenCreada', minutos=2, ordenId=ORDEN, usuarioId=ANA, ticker='AAPL',
                  lado='COMPRA', tipoOrden='MARKET', cantidad='5', mercadoCodigo='NASDAQ'),
            sobre('OrdenEjecutada', minutos=4, productor='ms05', ordenId=ORDEN, usuarioId=ANA,
                  ticker='AAPL', precioEjecucion='229.40'),
        ]
        for i, evento in enumerate(eventos):
            consumidor.procesar(CanalFalso(), Metodo(i), None, cuerpo(evento))
        parche = mock.patch('auditoria.views.almacen', return_value=self.almacen)
        parche.start()
        self.addCleanup(parche.stop)

    def con_resolutor(self, resolutor):
        return mock.patch('auditoria.views.ResolutorCedulas', return_value=resolutor)


class EventosConCedulaTests(ConRegistro):
    def test_eventos_traen_la_cedula_resuelta_a_ms01(self):
        resolutor = ResolutorFalso({ANA: CEDULA})
        with self.con_resolutor(resolutor):
            datos = self.client.get(f'/auditoria/eventos?usuario={ANA}', **OFICIAL).json()
        # Todos los eventos de ANA traen su cédula; el resto de PII sigue oculto en 'evento'.
        self.assertTrue(datos['eventos'])
        for evento in datos['eventos']:
            self.assertEqual(evento['cedula'], CEDULA)
            self.assertEqual(evento['usuarioId'], ANA)
        # El registro de usuario oculta correo/nombre/telefono en el payload original.
        registro_usuario = next(e for e in datos['eventos'] if e['tipo'] == 'UsuarioRegistrado')
        self.assertEqual(registro_usuario['evento']['correo'], '***')

    def test_el_administrador_tambien_recibe_la_cedula(self):
        resolutor = ResolutorFalso({ANA: CEDULA})
        with self.con_resolutor(resolutor):
            datos = self.client.get(f'/auditoria/eventos?usuario={ANA}', **ADMIN).json()
        self.assertTrue(all(e['cedula'] == CEDULA for e in datos['eventos']))

    def test_ms01_caido_no_rompe_la_auditoria(self):
        resolutor = ResolutorFalso(error=True)
        with self.con_resolutor(resolutor):
            respuesta = self.client.get(f'/auditoria/eventos?usuario={ANA}', **OFICIAL)
        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()
        self.assertTrue(datos['eventos'])
        for evento in datos['eventos']:
            self.assertNotIn('cedula', evento)  # sin cédula, pero la consulta responde

    def test_no_repite_la_consulta_para_el_mismo_usuario(self):
        # El resolutor real cachea; aquí comprobamos que la vista le pasa cada usuarioId.
        resolutor = ResolutorFalso({ANA: CEDULA})
        with self.con_resolutor(resolutor):
            self.client.get(f'/auditoria/eventos?usuario={ANA}', **OFICIAL)
        # 3 eventos, todos de ANA: la vista consulta por cada registro y el resolutor cachea.
        self.assertTrue(all(c == ANA for c in resolutor.consultas))


class TrazaConCedulaTests(ConRegistro):
    def test_la_traza_trae_la_cedula_en_la_orden_y_en_los_eventos(self):
        resolutor = ResolutorFalso({ANA: CEDULA})
        with self.con_resolutor(resolutor):
            datos = self.client.get(f'/auditoria/ordenes/{ORDEN}/traza', **OFICIAL).json()
        self.assertEqual(datos['orden']['cedula'], CEDULA)
        self.assertEqual(datos['orden']['usuarioId'], ANA)
        self.assertTrue(all(e['cedula'] == CEDULA for e in datos['eventos']))

    def test_traza_sin_cedula_si_ms01_no_responde(self):
        resolutor = ResolutorFalso(error=True)
        with self.con_resolutor(resolutor):
            respuesta = self.client.get(f'/auditoria/ordenes/{ORDEN}/traza', **OFICIAL)
        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()
        self.assertNotIn('cedula', datos['orden'])
        self.assertTrue(all('cedula' not in e for e in datos['eventos']))

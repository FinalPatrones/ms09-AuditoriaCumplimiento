from django.test import SimpleTestCase

from auditoria import traza
from auditoria.cadena import Cabeza, encadenar
from auditoria.evento import leer_evento

from .apoyo import INICIO, cuerpo, sobre

ORDEN = '0b7c5a9e-1d4e-4b8a-9c7e-1f2d3c4b5a60'
USUARIO = '9fdefe00-c8a8-4800-91e3-cd9c806ca1a1'


def registros(*eventos):
    """Encadena los eventos como lo haría el consumidor (sin Elasticsearch)."""
    salida, cabeza = [], None
    for evento in eventos:
        registro = encadenar(leer_evento(cuerpo(evento)).contenido(INICIO), cabeza)
        salida.append(registro)
        cabeza = Cabeza(registro['secuencia'], registro['hash'])
    return salida


def orden_ejecutada():
    # La confirmación (null → PENDIENTE) se encadena antes que OrdenCreada, como en producción.
    return registros(
        sobre('OrdenEstadoCambiado', minutos=0, ordenId=ORDEN, usuarioId=USUARIO, estadoAnterior=None,
              estadoNuevo='PENDIENTE', actor='USUARIO', motivo='Orden confirmada por el usuario.'),
        sobre('OrdenCreada', minutos=0, ordenId=ORDEN, usuarioId=USUARIO, ticker='AAPL', lado='COMPRA',
              tipoOrden='MARKET', cantidad='5', moneda='USD', mercadoCodigo='NASDAQ', encolada=True,
              montoEstimado='1150.00'),
        sobre('OrdenEstadoCambiado', minutos=30, ordenId=ORDEN, usuarioId=USUARIO, estadoAnterior='PENDIENTE',
              estadoNuevo='ENVIADA', actor='SISTEMA', motivo='Mercado abierto: se libera la orden.'),
        sobre('OrdenEjecucionParcial', minutos=31, productor='ms05', ordenId=ORDEN, usuarioId=USUARIO,
              ticker='AAPL', cantidadEjecutada='2', precioEjecucion='229.10', cantidadPendiente='3'),
        sobre('OrdenEjecutada', minutos=32, productor='ms05', ordenId=ORDEN, usuarioId=USUARIO, ticker='AAPL',
              cantidadEjecutada='3', precioEjecucion='229.40', cantidadPendiente='0', mercadoCodigo='NASDAQ'),
    )


class EtapasTests(SimpleTestCase):
    def test_etapa_por_tipo_y_por_estado(self):
        casos = {
            ('OrdenCreada', None): traza.CREACION,
            ('OrdenLista', None): traza.ENVIO,
            ('OrdenEjecutada', None): traza.EJECUCION,
            ('OrdenRechazada', None): traza.RECHAZO,
            ('OrdenCancelada', None): traza.CANCELACION,
            ('OrdenEstadoCambiado', 'PENDIENTE'): traza.VALIDACION,
            ('OrdenEstadoCambiado', 'EN_REVISION'): traza.REVISION,
            ('OrdenEstadoCambiado', 'EXPIRADA'): traza.CANCELACION,
            ('OrdenEstadoCambiado', 'DESCONOCIDO'): traza.OTRO,
            ('SaldoActualizado', None): traza.OTRO,
        }
        for (tipo, estado), etapa in casos.items():
            with self.subTest(tipo=tipo, estado=estado):
                self.assertEqual(traza.etapa_de({'tipo': tipo, 'evento': {'estadoNuevo': estado}}), etapa)


class ArmarTests(SimpleTestCase):
    def test_traza_completa_de_una_orden_ejecutada(self):
        resultado = traza.armar(ORDEN, orden_ejecutada())
        self.assertEqual([e['etapa'] for e in resultado['etapas']],
                         [traza.CREACION, traza.VALIDACION, traza.ENVIO, traza.EJECUCION, traza.EJECUCION])
        self.assertEqual(resultado['estadoActual'], 'EJECUTADA')
        self.assertTrue(resultado['finalizada'])
        self.assertEqual(resultado['hitos'],
                         {'creacion': True, 'validacion': True, 'envio': True, 'ejecucion': True})
        self.assertEqual(resultado['orden']['ticker'], 'AAPL')
        self.assertEqual(resultado['orden']['mercadoCodigo'], 'NASDAQ')
        creacion = resultado['etapas'][0]
        self.assertTrue(creacion['mercado']['encolada'])
        self.assertEqual(creacion['mercado']['montoEstimado'], '1150.00')
        envio = resultado['etapas'][2]
        self.assertEqual(envio['detalle']['estadoAnterior'], 'PENDIENTE')
        self.assertEqual(resultado['etapas'][3]['mercado']['precioEjecucion'], '229.10')
        self.assertEqual(resultado['desde'], '2026-11-10T15:00:00Z')
        self.assertEqual(resultado['hasta'], '2026-11-10T15:32:00Z')
        self.assertEqual(resultado['condicionesMercado'], [])

    def test_orden_viva_y_vencida(self):
        viva = traza.armar(ORDEN, orden_ejecutada()[:2])
        self.assertEqual(viva['estadoActual'], 'PENDIENTE')
        self.assertFalse(viva['finalizada'])
        self.assertFalse(viva['hitos']['envio'])
        vencida = traza.armar(ORDEN, registros(
            sobre('OrdenCreada', ordenId=ORDEN, usuarioId=USUARIO, ticker='AAPL'),
            sobre('OrdenCancelada', minutos=5, ordenId=ORDEN, usuarioId=USUARIO, motivo='VENCIMIENTO'),
        ))
        self.assertEqual(vencida['estadoActual'], 'EXPIRADA')
        self.assertEqual(vencida['etapas'][-1]['etapa'], traza.CANCELACION)

    def test_condiciones_de_mercado(self):
        mercado = registros(
            sobre('HorarioMercadoCambiado', minutos=10, productor='ms02', mercadoCodigo='NASDAQ',
                  cambio='FERIADO'),
            sobre('MercadoAbierto', minutos=30, productor='ms02', mercadoCodigo='NASDAQ'),
        )
        resultado = traza.armar(ORDEN, orden_ejecutada(), mercado)
        self.assertEqual([c['tipo'] for c in resultado['condicionesMercado']],
                         ['HorarioMercadoCambiado', 'MercadoAbierto'])
        self.assertEqual(resultado['condicionesMercado'][0]['detalle'],
                         {'mercadoCodigo': 'NASDAQ', 'cambio': 'FERIADO'})

    def test_mercado_y_ventana(self):
        orden = orden_ejecutada()
        self.assertEqual(traza.mercado(orden), 'NASDAQ')
        self.assertIsNone(traza.mercado(orden[:1]))
        self.assertIsNone(traza.ventana([]))
        self.assertEqual(traza.ventana(orden)[0], INICIO)

    def test_formato_viejo_con_datos_anidados(self):
        anidado = registros({'eventId': '6a1b7a3e-5d6c-4a3b-9f1e-2d3c4b5a6f70', 'tipo': 'OrdenCreada', 'version': 1,
                             'productor': 'ms04', 'ocurridoEn': INICIO.isoformat(),
                             'datos': {'ordenId': ORDEN, 'ticker': 'MSFT', 'mercadoCodigo': 'nyse'}})
        resultado = traza.armar(ORDEN, anidado)
        self.assertEqual(resultado['orden']['ticker'], 'MSFT')
        self.assertEqual(traza.mercado(anidado), 'NYSE')

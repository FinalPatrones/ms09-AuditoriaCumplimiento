"""Reglas de transacciones raras de S7-08 (AUD-312): orden de monto elevado,
cancelaciones masivas y retiro tras depósito sin operar."""

from datetime import timedelta
from unittest import mock

from django.test import TestCase

from cumplimiento import deteccion
from cumplimiento.models import ActividadOperacion, Anomalia

from .test_deteccion import OTRO, T0, USUARIO, configurar, ejecucion, evento, orden


def cancelada(minutos, motivo='USUARIO', usuario=USUARIO):
    return evento('OrdenCancelada', T0 + timedelta(minutes=minutos), usuario, motivo=motivo, cantidadEjecutada='0')


def saldo(minutos, tipo, monto, usuario=USUARIO):
    return evento('SaldoActualizado', T0 + timedelta(minutes=minutos), usuario, tipoMovimiento=tipo,
                  monto=str(monto), disponible='0', reservado='0', moneda='USD')


@mock.patch('cumplimiento.casos.cedula_de', return_value='')
class OrdenMontoElevadoTests(TestCase):
    def setUp(self):
        configurar('RAFAGA_ORDENES', activa=False)

    def test_marca_la_orden_grande_y_no_la_normal(self, _cedula):
        self.assertEqual(deteccion.procesar(orden(0, montoEstimado='24999.99')), [])
        anomalias = deteccion.procesar(orden(1, montoEstimado='30000'))
        self.assertEqual([a.regla for a in anomalias], ['ORDEN_MONTO_ELEVADO'])
        self.assertIn('Creó una orden por 30,000.00 USD; el umbral es 25,000.00 USD.', anomalias[0].explicacion)
        self.assertIsNone(anomalias[0].restriccion)  # solo marca

    def test_umbral_configurable(self, _cedula):
        configurar('ORDEN_MONTO_ELEVADO', monto_maximo=1000)
        self.assertEqual(len(deteccion.procesar(orden(0, montoEstimado='1500'))), 1)


@mock.patch('cumplimiento.casos.cedula_de', return_value='')
class CancelacionesMasivasTests(TestCase):
    def test_cinco_cancelaciones_del_usuario_marcan(self, _cedula):
        for i in range(3):
            deteccion.procesar(orden(i))
        for i in range(4):
            self.assertEqual(deteccion.procesar(cancelada(i + 1)), [])
        anomalias = deteccion.procesar(cancelada(5))
        self.assertEqual([a.regla for a in anomalias], ['CANCELACIONES_MASIVAS'])
        self.assertEqual(anomalias[0].metricas, {'canceladas': 5, 'creadas': 3, 'umbral': 5})

    def test_vencidas_o_del_broker_no_cuentan(self, _cedula):
        for i in range(6):
            deteccion.procesar(cancelada(i, motivo='EXPIRADA'))
            deteccion.procesar(cancelada(i, motivo='BROKER'))
        self.assertEqual(ActividadOperacion.objects.count(), 0)
        self.assertEqual(Anomalia.objects.count(), 0)


@mock.patch('cumplimiento.casos.cedula_de', return_value='')
class RetiroTrasDepositoTests(TestCase):
    def test_deposita_y_retira_sin_operar(self, _cedula):
        self.assertEqual(deteccion.procesar(saldo(0, 'DEPOSITO', 5000)), [])
        anomalias = deteccion.procesar(saldo(60, 'RETIRO', -4500))
        self.assertEqual([a.regla for a in anomalias], ['RETIRO_TRAS_DEPOSITO'])
        a = anomalias[0]
        self.assertEqual((a.metricas['depositado'], a.metricas['retirado'], a.metricas['operado']),
                         ('5000.00', '4500.00', '0.00'))
        self.assertIn('Depositó 5,000.00 USD y retiró 4,500.00 USD (90 %)', a.explicacion)

    def test_si_opero_no_marca(self, _cedula):
        deteccion.procesar(saldo(0, 'DEPOSITO', 5000))
        deteccion.procesar(ejecucion(T0 + timedelta(minutes=10), 10, 300))  # 3.000 USD = 60 %
        self.assertEqual(deteccion.procesar(saldo(60, 'RETIRO', -4500)), [])

    def test_retiro_parcial_o_deposito_chico_no_marcan(self, _cedula):
        deteccion.procesar(saldo(0, 'DEPOSITO', 5000))
        self.assertEqual(deteccion.procesar(saldo(30, 'RETIRO', -1000)), [])
        deteccion.procesar(saldo(0, 'DEPOSITO', 500, usuario=OTRO))
        self.assertEqual(deteccion.procesar(saldo(30, 'RETIRO', -500, usuario=OTRO)), [])

    def test_otros_movimientos_se_ignoran(self, _cedula):
        self.assertEqual(deteccion.procesar(saldo(0, 'RESERVA', -100)), [])
        self.assertEqual(deteccion.procesar(saldo(0, 'RETIRO', 'x')), [])
        self.assertEqual(ActividadOperacion.objects.filter(tipo='RETIRO').get().monto, None)
        self.assertEqual(ActividadOperacion.objects.count(), 1)


class TipoActividadTests(TestCase):
    def test_traducciones(self):
        self.assertEqual(deteccion.tipo_actividad('SaldoActualizado', {'tipoMovimiento': 'deposito'}), 'DEPOSITO')
        self.assertIsNone(deteccion.tipo_actividad('SaldoActualizado', {}))
        self.assertIsNone(deteccion.tipo_actividad('OrdenRechazada', {}))
        self.assertEqual(deteccion.tipo_actividad('OrdenCreada', {}), 'OrdenCreada')
        self.assertIsNone(deteccion.monto_de('OrdenCancelada', {'monto': '5'}))
        self.assertEqual(USUARIO, USUARIO)

"""Reglas de anomalía y detector (S6-07, AUD-173): ventanas de tiempo, umbrales,
restricción automática, outbox e idempotencia."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest import mock

from django.test import TestCase

from auditoria.consumidor import Consumidor
from auditoria.evento import leer_evento
from auditoria.registro import Registrador
from auditoria.tests.apoyo import AlmacenMemoria, CanalFalso, Metodo, cuerpo
from cumplimiento import deteccion
from cumplimiento.models import ActividadOperacion, Anomalia, EventoOutbox, ReglaAnomalia, Restriccion
from cumplimiento.reglas import REGLAS, Parametro, ParametrosInvalidos

USUARIO = '11111111-1111-4111-8111-111111111111'
OTRO = '22222222-2222-4222-8222-222222222222'
T0 = datetime(2026, 11, 13, 15, 0, tzinfo=UTC)

# Abrir un caso resuelve la cédula contra ms01 (cedula_de). En estas pruebas no hay red,
# así que se simula para todo el módulo (devuelve '' = sin cédula, que no afecta la detección).
_parche_cedula = mock.patch('cumplimiento.casos.cedula_de', return_value='')


def setUpModule():
    _parche_cedula.start()


def tearDownModule():
    _parche_cedula.stop()


def evento(tipo, momento, usuario=USUARIO, **datos):
    return leer_evento(cuerpo({
        'eventId': str(uuid.uuid4()), 'tipo': tipo, 'version': 1, 'productor': 'ms04',
        'ocurridoEn': momento.isoformat(), 'usuarioId': usuario, 'ordenId': str(uuid.uuid4()),
        'ticker': 'AAPL', **datos,
    }))


def orden(minutos, usuario=USUARIO, **datos):
    return evento('OrdenCreada', T0 + timedelta(minutes=minutos), usuario, **datos)


def ejecucion(momento, cantidad, precio, usuario=USUARIO):
    return evento('OrdenEjecutada', momento, usuario, cantidadEjecutada=str(cantidad), precioEjecucion=str(precio))


def configurar(codigo, activa=True, **parametros):
    regla = REGLAS[codigo]
    ReglaAnomalia.objects.update_or_create(codigo=codigo, defaults={
        'activa': activa, 'parametros': regla.validar(parametros)})


class RafagaTests(TestCase):
    def setUp(self):
        configurar('VOLUMEN_ATIPICO', activa=False)

    def test_bajo_el_umbral_no_marca(self):
        for i in range(9):
            self.assertEqual(deteccion.procesar(orden(i)), [])
        self.assertEqual(Anomalia.objects.count(), 0)
        self.assertEqual(ActividadOperacion.objects.count(), 9)

    def test_rafaga_marca_restringe_y_publica(self):
        anomalias = [a for i in range(10) for a in deteccion.procesar(orden(i * 0.5))]
        self.assertEqual(len(anomalias), 1)
        anomalia = anomalias[0]
        self.assertEqual(anomalia.regla, 'RAFAGA_ORDENES')
        self.assertEqual(anomalia.metricas, {'ordenes': 10, 'umbral': 10})
        self.assertIn('Creó 10 órdenes en 10 minutos', anomalia.explicacion)
        self.assertEqual(anomalia.ventana_hasta - anomalia.ventana_desde, timedelta(minutes=10))
        # Restricción automática de 4 h con UsuarioRestringido en el outbox (ms01 → Operaciones Restringidas).
        restriccion = anomalia.restriccion
        self.assertEqual((restriccion.origen, restriccion.horas), (Restriccion.Origen.AUTOMATICA, 4))
        self.assertIsNone(restriccion.restringida_por)
        self.assertTrue(restriccion.motivo.startswith('Automática (Ráfaga de órdenes): Creó 10'))
        tipos = list(EventoOutbox.objects.order_by('creado_en').values_list('tipo', flat=True))
        self.assertEqual(sorted(tipos), ['AnomaliaDetectada', 'CasoFraudeActualizado', 'UsuarioRestringido'])
        publicado = EventoOutbox.objects.get(tipo='AnomaliaDetectada').payload
        self.assertEqual(publicado['eventId'], str(anomalia.evento_anomalia))
        self.assertEqual(publicado['anomaliaId'], str(anomalia.id))
        self.assertTrue(publicado['restringido'])
        self.assertEqual(publicado['restriccionId'], str(restriccion.id))

    def test_ordenes_fuera_de_la_ventana_no_cuentan(self):
        for i in range(10):
            deteccion.procesar(orden(i * 2))  # 10 órdenes en 18 minutos: nunca 10 en 10
        self.assertEqual(Anomalia.objects.count(), 0)

    def test_no_repite_la_anomalia_dentro_de_la_ventana(self):
        for i in range(15):
            deteccion.procesar(orden(i * 0.1))
        self.assertEqual(Anomalia.objects.count(), 1)
        for i in range(10):  # una hora después, otra ráfaga: otra anomalía
            deteccion.procesar(orden(60 + i * 0.1))
        self.assertEqual(Anomalia.objects.count(), 2)

    def test_usuario_ya_restringido_enlaza_la_restriccion_vigente(self):
        for i in range(10):
            deteccion.procesar(orden(i * 0.1))
        for i in range(10):
            deteccion.procesar(orden(60 + i * 0.1))
        primera, segunda = Anomalia.objects.order_by('detectada_en')
        self.assertEqual(primera.restriccion_id, segunda.restriccion_id)
        self.assertEqual(Restriccion.objects.count(), 1)

    def test_sin_restringir_solo_marca(self):
        configurar('RAFAGA_ORDENES', restringir=False, max_ordenes=3)
        for i in range(3):
            deteccion.procesar(orden(i))
        anomalia = Anomalia.objects.get()
        self.assertIsNone(anomalia.restriccion)
        self.assertEqual(Restriccion.objects.count(), 0)
        self.assertFalse(EventoOutbox.objects.get(tipo='AnomaliaDetectada').payload['restringido'])

    def test_regla_inactiva_no_evalua(self):
        configurar('RAFAGA_ORDENES', activa=False)
        for i in range(20):
            deteccion.procesar(orden(i * 0.1))
        self.assertEqual(Anomalia.objects.count(), 0)

    def test_cada_usuario_tiene_su_ventana(self):
        for i in range(5):
            deteccion.procesar(orden(i, USUARIO))
            deteccion.procesar(orden(i, OTRO))
        self.assertEqual(Anomalia.objects.count(), 0)

    def test_evento_repetido_no_cuenta_dos_veces(self):
        repetido = orden(0)
        for _ in range(12):
            deteccion.procesar(repetido)
        self.assertEqual(ActividadOperacion.objects.count(), 1)
        self.assertEqual(Anomalia.objects.count(), 0)

    def test_eventos_que_no_son_operaciones_o_sin_usuario(self):
        self.assertEqual(deteccion.procesar(evento('SaldoActualizado', T0)), [])
        self.assertEqual(deteccion.procesar(evento('OrdenCreada', T0, usuario='no-uuid')), [])
        self.assertEqual(ActividadOperacion.objects.count(), 0)


class VolumenTests(TestCase):
    def setUp(self):
        configurar('RAFAGA_ORDENES', activa=False)

    def historial(self, dias=30, monto_diario=1000):
        """Una ejecución diaria de ``monto_diario`` USD en los ``dias`` anteriores."""
        for d in range(1, dias + 1):
            deteccion.procesar(ejecucion(T0 - timedelta(days=d), 10, monto_diario / 10))

    def test_monto_atipico_frente_a_su_promedio(self):
        self.historial()  # 30 000 USD en 30 días = 41,67 USD por ventana de 60 min
        anomalias = deteccion.procesar(ejecucion(T0, 100, 150))  # 15 000 USD en la ventana
        self.assertEqual(len(anomalias), 1)
        anomalia = anomalias[0]
        self.assertEqual(anomalia.regla, 'VOLUMEN_ATIPICO')
        self.assertEqual(anomalia.metricas['montoVentana'], '15000.00')
        self.assertEqual(anomalia.metricas['promedioPorVentana'], '41.67')
        self.assertEqual(anomalia.metricas['ejecucionesHistoria'], 30)
        self.assertIn('Ejecutó 15,000.00 USD en 60 minutos, 360.0 veces su promedio', anomalia.explicacion)
        # Por defecto esta regla solo marca: la decisión de restringir queda en cumplimiento.
        self.assertIsNone(anomalia.restriccion)
        self.assertFalse(anomalia.parametros['restringir'])

    def test_volumen_con_restriccion_configurada(self):
        configurar('VOLUMEN_ATIPICO', restringir=True, horas_restriccion=12)
        anomalia = deteccion.procesar(ejecucion(T0, 100, 150))[0]
        self.assertEqual(anomalia.restriccion.horas, 12)

    def test_bajo_el_monto_minimo_no_marca(self):
        self.historial()
        self.assertEqual(deteccion.procesar(ejecucion(T0, 10, 500)), [])  # 5 000 < 10 000

    def test_dentro_del_factor_no_marca(self):
        self.historial(monto_diario=100_000)  # promedio por ventana ≈ 4 166
        self.assertEqual(deteccion.procesar(ejecucion(T0, 100, 150)), [])  # 15 000 < 5 × 4 166

    def test_sin_historial_marca_y_lo_explica(self):
        anomalia = deteccion.procesar(ejecucion(T0, 100, 150))[0]
        self.assertIn('sin operaciones ejecutadas en los 30 días anteriores', anomalia.explicacion)
        self.assertIsNone(anomalia.metricas['veces'])

    def test_ejecucion_sin_precio_no_suma(self):
        deteccion.procesar(evento('OrdenEjecucionParcial', T0, cantidadEjecutada='5'))
        self.assertIsNone(ActividadOperacion.objects.get().monto)


class ParametrosTests(TestCase):
    def test_validar(self):
        regla = REGLAS['RAFAGA_ORDENES']
        self.assertEqual(regla.validar({'max_ordenes': 20})['max_ordenes'], 20)
        self.assertEqual(regla.validar({}, base={'max_ordenes': 7})['max_ordenes'], 7)
        casos = {
            'x': 1, 'max_ordenes': 1, 'ventana_minutos': 2.5, 'restringir': 'si', 'horas_restriccion': 30,
        }
        with self.assertRaises(ParametrosInvalidos) as error:
            regla.validar(casos)
        self.assertEqual(set(error.exception.campos), set(casos))
        with self.assertRaises(ParametrosInvalidos):
            regla.validar(['no', 'es', 'objeto'])
        with self.assertRaises(ParametrosInvalidos):
            REGLAS['VOLUMEN_ATIPICO'].validar({'factor': True})

    def test_parametro_decimal(self):
        self.assertEqual(Parametro(5.0, 1.5, 100).leer(7), 7.0)
        self.assertEqual(Parametro(5.0, 1.5, 100).a_json()['minimo'], 1.5)

    def test_configuracion_completa_parametros_viejos(self):
        ReglaAnomalia.objects.create(codigo='RAFAGA_ORDENES', activa=True,
                                     parametros={'max_ordenes': 3, 'obsoleto': 1})
        config = deteccion.configuracion('RAFAGA_ORDENES')
        self.assertEqual(config.parametros['max_ordenes'], 3)
        self.assertEqual(config.parametros['ventana_minutos'], 10)
        self.assertNotIn('obsoleto', config.parametros)

    def test_monto_de(self):
        self.assertEqual(deteccion.monto_de('OrdenCreada', {'montoEstimado': '1150.5'}), Decimal('1150.5'))
        self.assertIsNone(deteccion.monto_de('OrdenCreada', {'montoEstimado': 'abc'}))
        self.assertEqual(deteccion.monto_de('OrdenEjecutada', {'cantidadEjecutada': '2', 'precioEjecucion': '10.5'}),
                         Decimal('21.0000'))


class ConsumidorConDetectorTests(TestCase):
    def test_el_consumidor_detecta_y_reencola_si_el_detector_falla(self):
        configurar('VOLUMEN_ATIPICO', activa=False)
        configurar('RAFAGA_ORDENES', max_ordenes=2)
        almacen = AlmacenMemoria()
        consumidor = Consumidor(Registrador(almacen), espera_error=0, detectores=(deteccion.procesar,))
        canal = CanalFalso()
        crudo = [{'eventId': str(uuid.uuid4()), 'tipo': 'OrdenCreada', 'version': 1, 'productor': 'ms04',
                  'ocurridoEn': (T0 + timedelta(minutes=i)).isoformat(), 'usuarioId': USUARIO} for i in range(2)]
        consumidor.procesar(canal, Metodo(1), None, cuerpo(crudo[0]))
        with mock.patch.object(deteccion, 'configuracion', side_effect=RuntimeError('db01 caída')):
            consumidor.procesar(canal, Metodo(2), None, cuerpo(crudo[1]))
        self.assertEqual(canal.nacks, [(2, True)])
        self.assertEqual(Anomalia.objects.count(), 0)
        # La reentrega: ya está en la cadena (duplicado) pero la detección sí corre.
        consumidor.procesar(canal, Metodo(3), None, cuerpo(crudo[1]))
        self.assertEqual(canal.acks, [1, 3])
        self.assertEqual(Anomalia.objects.count(), 1)
        self.assertEqual(len(list(almacen.recorrer())), 2)

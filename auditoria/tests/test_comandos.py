from io import StringIO
from unittest import mock

import pika.exceptions
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings
from elasticsearch import ConnectionError as ErrorConexion

from auditoria.management.commands import consumir_eventos

from .apoyo import AlmacenMemoria, CanalFalso, Metodo, cuerpo, sobre


class VerificarCadenaTests(SimpleTestCase):
    def setUp(self):
        from auditoria.consumidor import Consumidor
        from auditoria.registro import Registrador

        self.almacen = AlmacenMemoria()
        consumidor = Consumidor(Registrador(self.almacen), espera_error=0)
        for i in range(3):
            consumidor.procesar(CanalFalso(), Metodo(i), None, cuerpo(sobre('OrdenCreada', minutos=i)))
        parche = mock.patch('auditoria.management.commands.verificar_cadena.AlmacenAuditoria.desde_settings',
                            return_value=self.almacen)
        parche.start()
        self.addCleanup(parche.stop)

    def test_cadena_integra(self):
        salida = StringIO()
        call_command('verificar_cadena', stdout=salida)
        self.assertIn('Cadena íntegra: 3 registros', salida.getvalue())

    def test_cadena_rota_sale_con_error(self):
        self.almacen.borrar(2)
        with self.assertRaisesMessage(CommandError, 'SECUENCIA_FALTANTE'):
            call_command('verificar_cadena')


class ConexionFalsa:
    def __init__(self, consumir):
        self.canal = mock.Mock()
        self.canal.start_consuming.side_effect = consumir
        self.is_open = True
        self.cerrada = False

    def channel(self):
        return self.canal

    def close(self):
        self.cerrada = True


@override_settings(RABBITMQ_COLA='ms09.eventos', RABBITMQ_PREFETCH=1)
class ConsumirEventosTests(SimpleTestCase):
    def setUp(self):
        self.almacen = AlmacenMemoria()
        for objetivo, valor in (
            ('AlmacenAuditoria.desde_settings', mock.Mock(return_value=self.almacen)),
            ('time.sleep', mock.Mock()),
            ('signal.signal', mock.Mock()),
        ):
            parche = mock.patch(f'auditoria.management.commands.consumir_eventos.{objetivo}', valor)
            parche.start()
            self.addCleanup(parche.stop)

    def test_prepara_el_mapeo_y_consume_hasta_sigterm(self):
        conexion = ConexionFalsa(KeyboardInterrupt)
        with mock.patch.object(consumir_eventos, 'conectar', return_value=conexion):
            call_command('consumir_eventos')
        self.assertTrue(self.almacen.preparado)
        conexion.canal.basic_qos.assert_called_once_with(prefetch_count=1)
        self.assertEqual(conexion.canal.basic_consume.call_args.kwargs['queue'], 'ms09.eventos')
        self.assertTrue(conexion.cerrada)

    def test_reconecta_si_rabbitmq_se_cae(self):
        caida = ConexionFalsa(pika.exceptions.AMQPConnectionError('caída'))
        buena = ConexionFalsa(KeyboardInterrupt)
        with mock.patch.object(consumir_eventos, 'conectar', side_effect=[caida, buena]) as conectar:
            call_command('consumir_eventos')
        self.assertEqual(conectar.call_count, 2)

    def test_el_callback_registra_en_la_cadena(self):
        def consumir():
            callback = conexion.canal.basic_consume.call_args.kwargs['on_message_callback']
            callback(CanalFalso(), Metodo(1), None, cuerpo(sobre('OrdenCreada')))
            raise KeyboardInterrupt

        conexion = ConexionFalsa(consumir)
        with mock.patch.object(consumir_eventos, 'conectar', return_value=conexion):
            call_command('consumir_eventos')
        self.assertEqual(len(list(self.almacen.recorrer())), 1)

    def test_espera_a_db06_antes_de_preparar(self):
        almacen = mock.Mock()
        almacen.preparar.side_effect = [ErrorConexion('caída'), None]
        consumir_eventos.preparar_almacen(almacen)
        self.assertEqual(almacen.preparar.call_count, 2)

    def test_sigterm_mientras_espera_a_db06(self):
        with mock.patch.object(consumir_eventos, 'preparar_almacen', side_effect=KeyboardInterrupt), \
                mock.patch.object(consumir_eventos, 'conectar') as conectar:
            call_command('consumir_eventos')
        conectar.assert_not_called()


class ConectarTests(SimpleTestCase):
    @override_settings(RABBITMQ_URL='amqp://ms09:x@inf02:5672/%2Fsoporte')
    def test_conectar_usa_la_url_de_soporte(self):
        with mock.patch('auditoria.consumidor.pika.BlockingConnection') as conexion:
            from auditoria.consumidor import conectar

            conectar()
        parametros = conexion.call_args.args[0]
        self.assertEqual(parametros.virtual_host, '/soporte')
        self.assertEqual(parametros.heartbeat, 60)

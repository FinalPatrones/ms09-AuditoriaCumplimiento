import uuid
from unittest import mock

import pika.exceptions
from django.core.management import call_command
from django.test import TestCase, override_settings

from cumplimiento import restricciones
from cumplimiento.management.commands import publicar_outbox
from cumplimiento.models import EventoOutbox
from cumplimiento.publicador import conectar

USUARIO = uuid.UUID('11111111-1111-4111-8111-111111111111')


def conexion_falsa(canal, al_dormir=KeyboardInterrupt):
    conexion = mock.Mock(is_open=True)
    conexion.channel.return_value = canal
    conexion.sleep.side_effect = al_dormir  # el primer ciclo sin pendientes termina la prueba
    return conexion


@override_settings(OUTBOX_LOTE=100, OUTBOX_INTERVALO_SEGUNDOS=0)
class ComandoPublicarOutboxTest(TestCase):
    def setUp(self):
        espera = mock.patch.object(publicar_outbox.time, 'sleep')
        espera.start()
        self.addCleanup(espera.stop)

    def test_publica_con_confirms_hasta_que_no_hay_pendientes(self):
        restricciones.restringir(USUARIO, 'Volumen atípico', 6, None)
        canal = mock.Mock()
        conexion = conexion_falsa(canal)

        with mock.patch.object(publicar_outbox, 'conectar', return_value=conexion):
            call_command('publicar_outbox')

        canal.confirm_delivery.assert_called_once()
        self.assertEqual(canal.basic_publish.call_count, 1)
        self.assertFalse(EventoOutbox.objects.filter(publicado_en__isnull=True).exists())
        conexion.close.assert_called_once()

    def test_reconecta_si_rabbitmq_se_cae_y_el_evento_sigue_pendiente(self):
        restricciones.restringir(USUARIO, 'Volumen atípico', 6, None)
        canal_caido = mock.Mock()
        canal_caido.basic_publish.side_effect = pika.exceptions.UnroutableError([])
        caida = conexion_falsa(canal_caido)
        buena = conexion_falsa(mock.Mock())

        with mock.patch.object(publicar_outbox, 'conectar',
                               side_effect=[pika.exceptions.AMQPConnectionError(), caida, buena]) as conectar:
            call_command('publicar_outbox')

        self.assertEqual(conectar.call_count, 3)
        caida.close.assert_called_once()
        buena.channel.return_value.basic_publish.assert_called_once()
        self.assertFalse(EventoOutbox.objects.filter(publicado_en__isnull=True).exists())

    def test_conectar_usa_la_url_de_critico(self):
        with override_settings(RABBITMQ_URL_CRITICO='amqp://ms09:clave@inf02:5672/%2Fcritico'), \
                mock.patch('cumplimiento.publicador.pika.BlockingConnection') as conexion:
            conectar()
        parametros = conexion.call_args.args[0]
        self.assertEqual(parametros.virtual_host, '/critico')
        self.assertEqual(parametros.credentials.username, 'ms09')

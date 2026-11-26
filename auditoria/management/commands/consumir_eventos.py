"""Consumidor de eventos de ms09 (S5-03). Corre como contenedor aparte (inf04:
``ms09-consumidor``), con la misma imagen que el servidor web.

Debe haber **uno solo**: es el único escritor de la cadena de hashes.
"""

import logging
import signal
import time

import pika.exceptions
from django.conf import settings
from django.core.management.base import BaseCommand
from elasticsearch import ApiError, TransportError

from cumplimiento import deteccion

from ...almacen import AlmacenAuditoria
from ...consumidor import Consumidor, conectar
from ...registro import Registrador

log = logging.getLogger(__name__)

ESPERA_RECONEXION_SEGUNDOS = 5


def _detener(_signum, _frame):
    raise KeyboardInterrupt


def preparar_almacen(almacen: AlmacenAuditoria) -> None:
    """Instala el mapeo antes del primer documento; espera a que db06 responda."""
    while True:
        try:
            almacen.preparar()
            return
        except (ApiError, TransportError) as exc:
            log.warning('db06 no disponible (%s); reintento en %ss', type(exc).__name__, ESPERA_RECONEXION_SEGUNDOS)
            time.sleep(ESPERA_RECONEXION_SEGUNDOS)


class Command(BaseCommand):
    help = ('Consume ms09.eventos (/soporte), registra cada evento en la cadena de auditoría (db06) '
            'y evalúa las reglas de anomalía.')

    def handle(self, *args, **_opciones):
        signal.signal(signal.SIGTERM, _detener)
        try:
            almacen = AlmacenAuditoria.desde_settings()
            preparar_almacen(almacen)
            consumidor = Consumidor(Registrador(almacen), detectores=(deteccion.procesar,))
        except KeyboardInterrupt:
            return
        while True:
            conexion = None
            try:
                conexion = conectar()
                canal = conexion.channel()
                canal.basic_qos(prefetch_count=settings.RABBITMQ_PREFETCH)
                canal.basic_consume(queue=settings.RABBITMQ_COLA, on_message_callback=consumidor.procesar)
                log.info('Escuchando la cola %s', settings.RABBITMQ_COLA)
                canal.start_consuming()
            except KeyboardInterrupt:
                log.info('Deteniendo el consumidor')
                if conexion and conexion.is_open:
                    conexion.close()
                return
            except pika.exceptions.AMQPError as exc:
                log.warning('Conexión con RabbitMQ perdida (%s); reintento en %ss',
                            type(exc).__name__, ESPERA_RECONEXION_SEGUNDOS)
                time.sleep(ESPERA_RECONEXION_SEGUNDOS)

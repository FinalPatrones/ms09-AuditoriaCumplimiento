"""Publicador del outbox de ms09 (S5-16). Corre como contenedor aparte (inf04:
``ms09-publicador``), con la misma imagen que el servidor web.

Si RabbitMQ está caído, los eventos esperan en db01 y salen al volver.
"""

import logging
import signal
import time

import pika.exceptions
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import DatabaseError

from ...publicador import conectar, publicar_pendientes

log = logging.getLogger(__name__)

ESPERA_RECONEXION_SEGUNDOS = 5


def _detener(_signum, _frame):
    raise KeyboardInterrupt


class Command(BaseCommand):
    help = 'Publica en /critico (inf02) los eventos pendientes del outbox de ms09.'

    def handle(self, *args, **_opciones):
        signal.signal(signal.SIGTERM, _detener)
        while True:
            conexion = None
            try:
                conexion = conectar()
                canal = conexion.channel()
                canal.confirm_delivery()
                log.info('Publicador del outbox activo en /critico')
                while True:
                    if publicar_pendientes(canal, settings.OUTBOX_LOTE) == 0:
                        conexion.sleep(settings.OUTBOX_INTERVALO_SEGUNDOS)
            except KeyboardInterrupt:
                log.info('Deteniendo el publicador')
                if conexion and conexion.is_open:
                    conexion.close()
                return
            except (pika.exceptions.AMQPError, DatabaseError) as exc:
                log.warning('No se pudo publicar (%s: %s); los eventos esperan en el outbox, reintento en %ss',
                            type(exc).__name__, exc, ESPERA_RECONEXION_SEGUNDOS)
                if conexion and conexion.is_open:
                    try:
                        conexion.close()
                    except pika.exceptions.AMQPError:
                        pass
                time.sleep(ESPERA_RECONEXION_SEGUNDOS)

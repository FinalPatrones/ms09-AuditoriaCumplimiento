"""Consumo de ``ms09.eventos`` (inf02, vhost /soporte): todos los eventos de negocio.

La cola y su binding ``#`` los crea inf05 (rol bases_datos); aquí se usan en modo
pasivo. Los eventos de /critico llegan copiados por el Shovel.

Por cada mensaje:

1. Se valida el sobre. Si no cumple el contrato: ``nack`` sin reencolar (DLQ).
2. Se agrega a la cadena en Elasticsearch.
3. ``ack`` DESPUÉS de que Elasticsearch confirmó la escritura, nunca antes.

Errores de Elasticsearch:

- 400 (el documento no cabe en el mapeo): permanente, a la DLQ.
- Cualquier otro (caído, timeout): se reencola y se espera; el orden se mantiene
  porque el prefetch es 1.

La auditoría nunca frena una transacción: si ms09 o db06 se caen, los eventos esperan
en la cola y se registran al volver.
"""

import logging
import time
from collections.abc import Callable, Sequence

import pika
from django.conf import settings
from elasticsearch import BadRequestError

from .evento import Evento, EventoInvalido, leer_evento
from .registro import Registrador

log = logging.getLogger(__name__)

ESPERA_ERROR_SEGUNDOS = 5


def conectar() -> pika.BlockingConnection:
    parametros = pika.URLParameters(settings.RABBITMQ_URL)
    parametros.heartbeat = 60
    parametros.blocked_connection_timeout = 30
    return pika.BlockingConnection(parametros)


class Consumidor:
    """``detectores``: funciones que reciben cada evento después de registrarlo (S6-07: la
    detección de anomalías de ``cumplimiento``). Se llaman también con un evento repetido,
    porque un intento anterior pudo fallar después de registrarlo y antes de detectar; cada
    detector debe ser idempotente por ``eventId``. Si uno falla, el mensaje se reencola."""

    def __init__(self, registrador: Registrador, espera_error: float = ESPERA_ERROR_SEGUNDOS,
                 detectores: Sequence[Callable[[Evento], object]] = ()):
        self.registrador = registrador
        self.espera_error = espera_error
        self.detectores = tuple(detectores)

    def procesar(self, canal, metodo, _propiedades, cuerpo) -> None:
        """Callback de pika."""
        try:
            evento = leer_evento(cuerpo)
        except EventoInvalido as exc:
            log.error('Mensaje descartado, sobre inválido (va a la DLQ): %s', exc)
            canal.basic_nack(delivery_tag=metodo.delivery_tag, requeue=False)
            return

        try:
            nuevo = self.registrador.registrar(evento)
        except BadRequestError as exc:
            log.error('Evento %s (%s) rechazado por Elasticsearch (va a la DLQ): %s',
                      evento.event_id, evento.tipo, exc)
            canal.basic_nack(delivery_tag=metodo.delivery_tag, requeue=False)
            return
        except Exception:
            log.exception('No se pudo registrar el evento %s (%s); se reencola', evento.event_id, evento.tipo)
            time.sleep(self.espera_error)
            canal.basic_nack(delivery_tag=metodo.delivery_tag, requeue=True)
            return

        if nuevo:
            cabeza = self.registrador.cabeza()
            log.info('Registrado %s %s (secuencia %s)', evento.tipo, evento.event_id,
                     cabeza.secuencia if cabeza else '?')

        try:
            for detector in self.detectores:
                detector(evento)
        except Exception:
            log.exception('Falló la detección sobre el evento %s (%s); se reencola', evento.event_id, evento.tipo)
            time.sleep(self.espera_error)
            canal.basic_nack(delivery_tag=metodo.delivery_tag, requeue=True)
            return
        canal.basic_ack(delivery_tag=metodo.delivery_tag)

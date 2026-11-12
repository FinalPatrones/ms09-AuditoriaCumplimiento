"""Publicador del outbox de ms09 hacia ``/critico`` (S5-16, mismo patrón que ms05).

Toma las filas con ``publicado_en`` nulo en orden de creación, las publica en
``acciones.eventos`` con la clave de enrutamiento = tipo del evento y las marca como
publicadas **después** del confirm de RabbitMQ. El ``eventId`` viaja como ``message_id``,
con entrega persistente y ``mandatory``.

Entrega *al menos una vez*: si el proceso cae entre el confirm y la marca, el evento se
vuelve a publicar con el mismo ``eventId`` y el inbox de ms01 lo descarta.

En ``/critico`` lo consumen ms01 y ms04 (bindings de inf05); el Shovel lo copia a
``/soporte`` para ms08 y para el registro de auditoría de ms09.
"""

import logging

import pika
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import EventoOutbox
from .sobre import serializar

log = logging.getLogger(__name__)


def conectar() -> pika.BlockingConnection:
    parametros = pika.URLParameters(settings.RABBITMQ_URL_CRITICO)
    parametros.heartbeat = 60
    parametros.blocked_connection_timeout = 30
    return pika.BlockingConnection(parametros)


def publicar_pendientes(canal, lote: int) -> int:
    """Publica hasta ``lote`` eventos pendientes; devuelve cuántos quedaron publicados.

    El canal debe tener ``confirm_delivery()``: ``basic_publish`` lanza si el broker no
    confirma o no pudo enrutar. Lo publicado antes del fallo queda marcado y el error se
    propaga para que el llamador reconecte.
    """
    publicados = 0
    error = None
    with transaction.atomic():
        pendientes = (EventoOutbox.objects.select_for_update(skip_locked=True)
                      .filter(publicado_en__isnull=True).order_by('creado_en')[:lote])
        for evento in pendientes:
            try:
                canal.basic_publish(
                    exchange=settings.RABBITMQ_EXCHANGE,
                    routing_key=evento.tipo,
                    body=serializar(evento.payload),
                    properties=pika.BasicProperties(
                        message_id=str(evento.event_id),
                        type=evento.tipo,
                        content_type='application/json',
                        delivery_mode=pika.DeliveryMode.Persistent,
                    ),
                    mandatory=True,
                )
            except Exception as exc:
                error = exc
                break
            evento.publicado_en = timezone.now()
            evento.save(update_fields=['publicado_en'])
            publicados += 1
            log.info('Publicado %s %s', evento.tipo, evento.event_id)
    if error is not None:
        raise error
    return publicados


def reenviar(event_id) -> bool:
    """Vuelve a dejar pendiente un evento ya publicado (mismo ``eventId``).

    Sirve para probar el inbox de los consumidores: el duplicado no debe cambiar nada.
    """
    return EventoOutbox.objects.filter(event_id=event_id).update(publicado_en=None) == 1

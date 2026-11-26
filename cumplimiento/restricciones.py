"""Restringir y levantar la restricción de un usuario (S5-16, RF-20, RF-33, CU-21).

Cada operación guarda el cambio y su evento en el outbox **en la misma transacción**;
``publicar_outbox`` lo lleva después a ``/critico``. ms01 aplica el evento (con inbox por
``eventId``), cambia el estado del usuario, revoca sus access tokens y publica
``UsuarioEstadoCambiado``; ms04 rechaza las órdenes mientras el token diga
``OPERACIONES_RESTRINGIDAS``.

La detección automática (S6-07, AUD-173, ``deteccion.py``) llama a ``restringir`` con
``origen=AUTOMATICA`` y sin actor.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import EventoOutbox, Restriccion
from .sobre import RESTRICCION_LEVANTADA, USUARIO_RESTRINGIDO, crear_sobre, iso

MOTIVO_MINIMO = 5
MOTIVO_MAXIMO = 300


class DatosInvalidos(ValueError):
    def __init__(self, campos: dict[str, str]):
        super().__init__(', '.join(f'{k}: {v}' for k, v in campos.items()))
        self.campos = campos


class YaRestringido(Exception):
    def __init__(self, restriccion: Restriccion):
        super().__init__(f'El usuario {restriccion.usuario_id} ya tiene una restricción vigente')
        self.restriccion = restriccion


@dataclass(frozen=True)
class Levantamiento:
    usuario_id: uuid.UUID
    event_id: uuid.UUID
    levantada_en: datetime
    # La restricción que se cerró; None si ms09 no tenía una vigente (p. ej. la puso el
    # administrador directo en ms01). El evento se publica igual: ms01 lo ignora si el
    # usuario no está restringido.
    restriccion: Restriccion | None


def _motivo(valor, obligatorio: bool) -> str:
    if valor is not None and not isinstance(valor, str):
        raise DatosInvalidos({'motivo': 'debe ser texto'})
    texto = (valor or '').strip()
    if not texto and not obligatorio:
        return ''
    if not MOTIVO_MINIMO <= len(texto) <= MOTIVO_MAXIMO:
        raise DatosInvalidos({'motivo': f'entre {MOTIVO_MINIMO} y {MOTIVO_MAXIMO} caracteres'})
    return texto


def _horas(valor) -> int:
    minimo, maximo = settings.RESTRICCION_HORAS_MINIMAS, settings.RESTRICCION_HORAS_MAXIMAS
    if isinstance(valor, bool) or not isinstance(valor, int) or not minimo <= valor <= maximo:
        raise DatosInvalidos({'horas': f'número entero de {minimo} a {maximo}'})
    return valor


def vigente(usuario_id: uuid.UUID) -> Restriccion | None:
    return Restriccion.objects.filter(usuario_id=usuario_id, levantada_en__isnull=True).first()


def encolar(tipo: str, ocurrido_en: datetime, datos: dict, event_id: uuid.UUID | None = None) -> uuid.UUID:
    """Guarda el evento en el outbox (en la transacción del llamador)."""
    event_id = event_id or uuid.uuid4()
    EventoOutbox.objects.create(
        event_id=event_id, tipo=tipo, payload=crear_sobre(tipo, ocurrido_en, datos, event_id))
    return event_id


def restringir(usuario_id: uuid.UUID, motivo, horas, actor_id: uuid.UUID | None,
               origen: str = Restriccion.Origen.MANUAL) -> Restriccion:
    """Abre la restricción y encola ``UsuarioRestringido``.

    :raises DatosInvalidos: motivo de 5 a 300 caracteres y horas de 2 a 24.
    :raises YaRestringido: ya hay una vigente (también si llega otra al mismo tiempo).
    """
    motivo = _motivo(motivo, obligatorio=True)
    horas = _horas(horas)
    ahora = timezone.now()
    vence = ahora + timedelta(hours=horas)
    try:
        with transaction.atomic():
            actual = vigente(usuario_id)
            if actual is not None:
                raise YaRestringido(actual)
            event_id = encolar(USUARIO_RESTRINGIDO, ahora, {
                'usuarioId': str(usuario_id),
                'motivo': motivo,
                'origen': str(origen),
                'horas': horas,
                'venceEn': iso(vence),
                'actorId': str(actor_id) if actor_id else None,
            })
            return Restriccion.objects.create(
                usuario_id=usuario_id, origen=origen, motivo=motivo, horas=horas,
                restringida_por=actor_id, restringida_en=ahora, vence_en=vence,
                evento_restriccion=event_id)
    except IntegrityError:
        # Otra petición abrió una restricción entre la consulta y el insert.
        actual = vigente(usuario_id)
        if actual is None:
            raise
        raise YaRestringido(actual) from None


def restringir_por_fraude(usuario_id: uuid.UUID, motivo: str, actor_id: uuid.UUID | None) -> Restriccion:
    """Restricción sin vencimiento de un caso de fraude confirmado (S7-08, AUD-312).

    Si el usuario ya tenía una vigente (p. ej. la automática de 4 h), se convierte en la de
    fraude en lugar de levantarla y abrir otra: así ms01 nunca lo ve activo entre las dos.
    En los dos casos se publica ``UsuarioRestringido`` sin ``venceEn`` (ms01 ignora el
    repetido si ya estaba restringido; ms08 le avisa con el nuevo motivo)."""
    motivo = _motivo(motivo, obligatorio=True)
    ahora = timezone.now()
    with transaction.atomic():
        actual = (Restriccion.objects.select_for_update()
                  .filter(usuario_id=usuario_id, levantada_en__isnull=True).first())
        event_id = encolar(USUARIO_RESTRINGIDO, ahora, {
            'usuarioId': str(usuario_id),
            'motivo': motivo,
            'origen': str(Restriccion.Origen.FRAUDE),
            'actorId': str(actor_id) if actor_id else None,
        })
        if actual is None:
            return Restriccion.objects.create(
                usuario_id=usuario_id, origen=Restriccion.Origen.FRAUDE, motivo=motivo, horas=None,
                restringida_por=actor_id, restringida_en=ahora, vence_en=None, evento_restriccion=event_id)
        actual.origen, actual.motivo, actual.horas, actual.vence_en = Restriccion.Origen.FRAUDE, motivo, None, None
        actual.save(update_fields=['origen', 'motivo', 'horas', 'vence_en'])
        return actual


def levantar(usuario_id: uuid.UUID, motivo, actor_id: uuid.UUID | None) -> Levantamiento:
    """Cierra la restricción vigente (si hay) y encola ``RestriccionLevantada``.

    :raises DatosInvalidos: si viene motivo, de 5 a 300 caracteres.
    """
    motivo = _motivo(motivo, obligatorio=False)
    ahora = timezone.now()
    with transaction.atomic():
        actual = (Restriccion.objects.select_for_update()
                  .filter(usuario_id=usuario_id, levantada_en__isnull=True).first())
        event_id = encolar(RESTRICCION_LEVANTADA, ahora, {
            'usuarioId': str(usuario_id),
            'motivo': motivo or None,
            'actorId': str(actor_id) if actor_id else None,
        })
        if actual is not None:
            actual.levantada_en = ahora
            actual.levantada_por = actor_id
            actual.motivo_levantamiento = motivo
            actual.evento_levantamiento = event_id
            actual.save(update_fields=[
                'levantada_en', 'levantada_por', 'motivo_levantamiento', 'evento_levantamiento'])
    return Levantamiento(usuario_id=usuario_id, event_id=event_id, levantada_en=ahora, restriccion=actual)

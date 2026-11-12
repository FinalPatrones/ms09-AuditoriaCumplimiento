"""Datos de cumplimiento en db01 (``bd_cumplimiento``): restricciones y outbox (S5-16).

Lo que se guarda aquí sí se edita (una restricción se levanta). El registro inmutable de
lo que pasó sigue siendo la cadena de db06: los eventos que publica ms09 vuelven por el
Shovel a ``/soporte`` y el consumidor de auditoría los encadena como cualquier otro.
"""

import uuid

from django.db import models


class Restriccion(models.Model):
    """Restricción de operaciones de un usuario (RF-20, RF-33).

    Dura de 2 a 24 horas (acta de la reunión 3). Al vencer **no** se levanta sola: queda
    vencida hasta que el administrador la levanta. Solo puede haber una vigente por usuario.
    """

    class Origen(models.TextChoices):
        MANUAL = 'MANUAL'
        AUTOMATICA = 'AUTOMATICA'  # reglas de anomalías (S6-07, AUD-173)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    usuario_id = models.UUIDField(db_index=True)
    origen = models.CharField(max_length=12, choices=Origen.choices, default=Origen.MANUAL)
    motivo = models.CharField(max_length=300)
    horas = models.PositiveSmallIntegerField()
    restringida_por = models.UUIDField(null=True, blank=True)
    restringida_en = models.DateTimeField()
    vence_en = models.DateTimeField()
    evento_restriccion = models.UUIDField(unique=True)
    levantada_en = models.DateTimeField(null=True, blank=True)
    levantada_por = models.UUIDField(null=True, blank=True)
    motivo_levantamiento = models.CharField(max_length=300, blank=True, default='')
    evento_levantamiento = models.UUIDField(null=True, blank=True, unique=True)

    class Meta:
        db_table = 'restriccion'
        constraints = [
            models.UniqueConstraint(
                fields=['usuario_id'],
                condition=models.Q(levantada_en__isnull=True),
                name='restriccion_una_vigente_por_usuario',
            ),
        ]

    def __str__(self):
        return f'{self.usuario_id} ({self.origen}, {self.restringida_en:%Y-%m-%d %H:%M})'

    @property
    def vigente(self) -> bool:
        return self.levantada_en is None


class EventoOutbox(models.Model):
    """Eventos pendientes de publicar en inf02 (outbox transaccional, como ms05)."""

    event_id = models.UUIDField(primary_key=True)
    tipo = models.CharField(max_length=100)
    payload = models.JSONField()
    creado_en = models.DateTimeField(auto_now_add=True)
    publicado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'outbox'
        indexes = [
            models.Index(
                fields=['creado_en'],
                name='outbox_pendientes_idx',
                condition=models.Q(publicado_en__isnull=True),
            ),
        ]

    def __str__(self):
        return f'{self.tipo}:{self.event_id}'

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
        FRAUDE = 'FRAUDE'  # caso de fraude confirmado (S7-08, AUD-312): sin vencimiento

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    usuario_id = models.UUIDField(db_index=True)
    origen = models.CharField(max_length=12, choices=Origen.choices, default=Origen.MANUAL)
    motivo = models.CharField(max_length=300)
    horas = models.PositiveSmallIntegerField(null=True, blank=True)
    restringida_por = models.UUIDField(null=True, blank=True)
    restringida_en = models.DateTimeField()
    # Sin vencimiento (None) solo con origen FRAUDE: dura hasta que se descarte el caso.
    vence_en = models.DateTimeField(null=True, blank=True)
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


class ReglaAnomalia(models.Model):
    """Configuración de una regla de anomalía (S6-07, AUD-173). La lógica vive en
    ``cumplimiento/reglas.py``; aquí solo si está activa y sus parámetros. Sin fila, la
    regla corre activa con sus parámetros por defecto."""

    codigo = models.CharField(primary_key=True, max_length=40)
    activa = models.BooleanField(default=True)
    parametros = models.JSONField(default=dict)
    actualizada_en = models.DateTimeField(auto_now=True)
    actualizada_por = models.UUIDField(null=True, blank=True)

    class Meta:
        db_table = 'regla_anomalia'

    def __str__(self):
        return f'{self.codigo} ({"activa" if self.activa else "inactiva"})'


class ActividadOperacion(models.Model):
    """Operaciones vistas por el detector: base de las ventanas de tiempo y, por su
    ``event_id``, el inbox que evita contar dos veces un evento reentregado."""

    event_id = models.UUIDField(primary_key=True)
    usuario_id = models.UUIDField()
    orden_id = models.UUIDField(null=True, blank=True)
    tipo = models.CharField(max_length=60)
    ticker = models.CharField(max_length=15, blank=True, default='')
    monto = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    ocurrido_en = models.DateTimeField()

    class Meta:
        db_table = 'actividad_operacion'
        indexes = [models.Index(fields=['usuario_id', 'tipo', 'ocurrido_en'], name='actividad_usuario_idx')]

    def __str__(self):
        return f'{self.tipo} {self.usuario_id} {self.ocurrido_en:%Y-%m-%d %H:%M}'


class Anomalia(models.Model):
    """Comportamiento atípico detectado por una regla (RF-20, RF-48, HU-51). El oficial de
    cumplimiento la investiga y la cierra como descartada o confirmada."""

    class Estado(models.TextChoices):
        NUEVA = 'NUEVA'
        EN_INVESTIGACION = 'EN_INVESTIGACION'
        DESCARTADA = 'DESCARTADA'
        CONFIRMADA = 'CONFIRMADA'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    usuario_id = models.UUIDField(db_index=True)
    regla = models.CharField(max_length=40)
    detectada_en = models.DateTimeField()
    ventana_desde = models.DateTimeField()
    ventana_hasta = models.DateTimeField()
    metricas = models.JSONField(default=dict)
    parametros = models.JSONField(default=dict)
    explicacion = models.CharField(max_length=500)
    evento_origen = models.UUIDField()
    evento_anomalia = models.UUIDField(unique=True)
    restriccion = models.ForeignKey(Restriccion, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='anomalias')
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.NUEVA)
    notas = models.TextField(blank=True, default='')
    revisada_por = models.UUIDField(null=True, blank=True)
    revisada_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'anomalia'
        indexes = [models.Index(fields=['usuario_id', 'regla', 'detectada_en'], name='anomalia_usuario_regla_idx')]

    def __str__(self):
        return f'{self.regla} {self.usuario_id} ({self.estado})'


class CasoFraude(models.Model):
    """Caso de un usuario sospechoso de fraude (S7-08, AUD-312, RF-20, RF-33, CU-21).

    Agrupa las anomalías del usuario y lleva la investigación. Se abre solo (una anomalía
    que restringe, o la segunda en pocos días) o a mano. Al **confirmarse**, el usuario
    queda marcado como fraudulento y restringido sin vencimiento; al **descartarse** se
    levanta esa restricción. Cada paso queda en ``AccionCaso`` (no se edita ni se borra) y
    viaja como ``CasoFraudeActualizado`` a la cadena de auditoría y a ms08.
    """

    class Estado(models.TextChoices):
        ABIERTO = 'ABIERTO'
        EN_INVESTIGACION = 'EN_INVESTIGACION'
        CONFIRMADO = 'CONFIRMADO'
        DESCARTADO = 'DESCARTADO'

    class Origen(models.TextChoices):
        AUTOMATICO = 'AUTOMATICO'
        MANUAL = 'MANUAL'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    numero = models.PositiveIntegerField(unique=True)
    usuario_id = models.UUIDField(db_index=True)
    # Único dato personal visible (S7-06). Se toma de la cadena de auditoría si existe.
    numero_documento = models.CharField(max_length=30, blank=True, default='')
    origen = models.CharField(max_length=12, choices=Origen.choices)
    resumen = models.CharField(max_length=500)
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.ABIERTO)
    abierto_por = models.UUIDField(null=True, blank=True)
    abierto_en = models.DateTimeField()
    actualizado_en = models.DateTimeField()
    cerrado_en = models.DateTimeField(null=True, blank=True)
    anomalias = models.ManyToManyField(Anomalia, related_name='casos', blank=True, db_table='caso_fraude_anomalia')
    restriccion = models.ForeignKey(Restriccion, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='casos_fraude')

    class Meta:
        db_table = 'caso_fraude'
        constraints = [
            models.UniqueConstraint(
                fields=['usuario_id'],
                condition=models.Q(estado__in=['ABIERTO', 'EN_INVESTIGACION']),
                name='caso_fraude_uno_activo_por_usuario',
            ),
        ]

    def __str__(self):
        return f'Caso {self.numero} {self.usuario_id} ({self.estado})'

    @property
    def activo(self) -> bool:
        return self.estado in (self.Estado.ABIERTO, self.Estado.EN_INVESTIGACION)


class AccionCaso(models.Model):
    """Historial append-only de un caso: quién hizo qué y cuándo (trazabilidad, AUD-312)."""

    class Tipo(models.TextChoices):
        APERTURA = 'APERTURA'
        NOTA = 'NOTA'
        CAMBIO_ESTADO = 'CAMBIO_ESTADO'
        ANOMALIA_VINCULADA = 'ANOMALIA_VINCULADA'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    caso = models.ForeignKey(CasoFraude, on_delete=models.PROTECT, related_name='acciones')
    tipo = models.CharField(max_length=20, choices=Tipo.choices)
    actor_id = models.UUIDField(null=True, blank=True)  # None = el sistema
    actor_roles = models.CharField(max_length=120, blank=True, default='')
    estado_anterior = models.CharField(max_length=20, blank=True, default='')
    estado_nuevo = models.CharField(max_length=20, blank=True, default='')
    detalle = models.TextField(blank=True, default='')
    anomalia = models.ForeignKey(Anomalia, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    evento = models.UUIDField(unique=True)
    creada_en = models.DateTimeField()

    class Meta:
        db_table = 'accion_caso'
        ordering = ['creada_en', 'id']

    def __str__(self):
        return f'{self.tipo} en el caso {self.caso_id}'


class ReporteAuditoria(models.Model):
    """Reporte de auditoría generado por el oficial de cumplimiento o el administrador
    (27-nov, HU-52, RF-58, CU-35). El contenido se calcula una vez y se guarda tal cual:
    descargarlo otra vez (JSON, CSV o PDF) entrega lo mismo que se vio al generarlo, y la
    ``huella`` (SHA-256 del contenido) permite comprobar que nadie lo cambió."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    numero = models.PositiveIntegerField(unique=True)
    generado_por = models.UUIDField()
    generado_roles = models.CharField(max_length=120, blank=True, default='')
    generado_en = models.DateTimeField()
    desde = models.DateTimeField()
    hasta = models.DateTimeField()
    usuario_id = models.UUIDField(null=True, blank=True, db_index=True)
    contenido = models.JSONField()
    huella = models.CharField(max_length=64)

    class Meta:
        db_table = 'reporte_auditoria'
        ordering = ['-generado_en', '-numero']

    def __str__(self):
        return f'Reporte {self.numero} ({self.generado_en:%Y-%m-%d %H:%M})'

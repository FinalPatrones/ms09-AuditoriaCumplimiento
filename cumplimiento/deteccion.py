"""Detección de anomalías sobre los eventos de negocio (S6-07, AUD-173).

La llama el consumidor de ms09 (``consumir_eventos``) con cada evento que llega de
``/soporte``, después de registrarlo en la cadena de auditoría. Por cada evento de
operación (``OrdenCreada``, ``OrdenEjecutada``, ``OrdenEjecucionParcial``):

1. Lo guarda en ``actividad_operacion``. Esa tabla es también el inbox: si el
   ``eventId`` ya estaba (reentrega), no se evalúa de nuevo.
2. Evalúa las reglas activas que escuchan ese tipo de evento.
3. Por cada hallazgo guarda la ``Anomalia`` con la explicación, encola
   ``AnomaliaDetectada`` y, si la regla lo pide, restringe al usuario con
   ``origen=AUTOMATICA`` (lo que publica ``UsuarioRestringido``: ms01 lo pasa a
   Operaciones Restringidas y ms08 le avisa).

Todo en una transacción: si algo falla, el consumidor reencola el mensaje y nada
queda a medias. Una misma regla no se vuelve a disparar para el usuario mientras la
anomalía anterior siga dentro de la ventana.
"""

import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.db import transaction

from auditoria.evento import Evento, datos_de

from . import casos, restricciones
from .models import ActividadOperacion, Anomalia, ReglaAnomalia
from .reglas import CANCELACION_USUARIO, DEPOSITO, REGLAS, RETIRO, Hallazgo, Regla
from .sobre import ANOMALIA_DETECTADA, iso

log = logging.getLogger(__name__)

# Eventos que mira el detector (``tipo_actividad`` los traduce al tipo de la actividad).
TIPOS_OPERACION = frozenset({'OrdenCreada', 'OrdenEjecutada', 'OrdenEjecucionParcial', 'OrdenCancelada',
                             'SaldoActualizado'})
MOVIMIENTOS = {'DEPOSITO': DEPOSITO, 'RETIRO': RETIRO}
MOTIVO_MAXIMO = restricciones.MOTIVO_MAXIMO


@dataclass(frozen=True)
class ConfiguracionRegla:
    regla: Regla
    activa: bool
    parametros: dict


def configuracion(codigo: str) -> ConfiguracionRegla:
    """La regla con su configuración guardada (o sus defectos si nunca se configuró)."""
    regla = REGLAS[codigo]
    fila = ReglaAnomalia.objects.filter(codigo=codigo).first()
    if fila is None:
        return ConfiguracionRegla(regla, True, regla.defectos())
    # Parámetros guardados con una versión anterior: se completan con los defectos actuales.
    parametros = {**regla.defectos(), **{k: v for k, v in fila.parametros.items() if k in regla.esquema()}}
    return ConfiguracionRegla(regla, fila.activa, parametros)


def _uuid(valor) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(valor)) if valor else None
    except ValueError:
        return None


def _decimal(valor) -> Decimal | None:
    try:
        return Decimal(str(valor)) if valor is not None else None
    except InvalidOperation:
        return None


def tipo_actividad(tipo: str, datos: dict) -> str | None:
    """Tipo con el que se guarda la operación, o ``None`` si las reglas no la miran:
    solo depósitos y retiros de ``SaldoActualizado`` y solo las cancelaciones del usuario."""
    if tipo == 'SaldoActualizado':
        return MOVIMIENTOS.get(str(datos.get('tipoMovimiento') or '').upper())
    if tipo == 'OrdenCancelada':
        return CANCELACION_USUARIO if str(datos.get('motivo') or '').upper() == 'USUARIO' else None
    return tipo if tipo in TIPOS_OPERACION else None


def monto_de(tipo: str, datos: dict) -> Decimal | None:
    """Monto en dinero de la operación: lo ejecutado, al crear el monto estimado y, en un
    depósito o retiro, el valor absoluto del movimiento."""
    if tipo == 'OrdenCreada':
        return _decimal(datos.get('montoEstimado'))
    if tipo in (DEPOSITO, RETIRO):
        monto = _decimal(datos.get('monto'))
        return abs(monto) if monto is not None else None
    if tipo == CANCELACION_USUARIO:
        return None
    cantidad, precio = _decimal(datos.get('cantidadEjecutada')), _decimal(datos.get('precioEjecucion'))
    if cantidad is None or precio is None:
        return None
    return (cantidad * precio).quantize(Decimal('0.0001'))


def _ya_marcada(usuario_id, regla: Regla, hallazgo: Hallazgo) -> bool:
    return Anomalia.objects.filter(usuario_id=usuario_id, regla=regla.codigo,
                                   detectada_en__gte=hallazgo.desde).exists()


def _registrar(usuario_id, evento: Evento, config: ConfiguracionRegla, hallazgo: Hallazgo) -> Anomalia:
    regla, parametros = config.regla, config.parametros
    anomalia = Anomalia(
        usuario_id=usuario_id, regla=regla.codigo, detectada_en=evento.ocurrido_en,
        ventana_desde=hallazgo.desde, ventana_hasta=hallazgo.hasta, metricas=hallazgo.metricas,
        parametros=parametros, explicacion=hallazgo.explicacion[:500], evento_origen=evento.event_id,
        evento_anomalia=uuid.uuid4())
    if parametros.get('restringir'):
        motivo = f'Automática ({regla.nombre}): {hallazgo.explicacion}'[:MOTIVO_MAXIMO]
        try:
            anomalia.restriccion = restricciones.restringir(
                usuario_id, motivo, parametros['horas_restriccion'], None,
                origen=restricciones.Restriccion.Origen.AUTOMATICA)
        except restricciones.YaRestringido as exc:
            anomalia.restriccion = exc.restriccion
    anomalia.save()
    casos.registrar_anomalia(anomalia)
    restricciones.encolar(ANOMALIA_DETECTADA, evento.ocurrido_en, {
        'usuarioId': str(usuario_id),
        'anomaliaId': str(anomalia.id),
        'regla': regla.codigo,
        'nombreRegla': regla.nombre,
        'explicacion': anomalia.explicacion,
        'metricas': hallazgo.metricas,
        'ventanaDesde': iso(hallazgo.desde),
        'ventanaHasta': iso(hallazgo.hasta),
        'restringido': anomalia.restriccion is not None,
        'restriccionId': str(anomalia.restriccion.id) if anomalia.restriccion else None,
    }, event_id=anomalia.evento_anomalia)
    log.warning('Anomalía %s para el usuario %s: %s', regla.codigo, usuario_id, hallazgo.explicacion)
    return anomalia


def procesar(evento: Evento) -> list[Anomalia]:
    """Evalúa el evento. Devuelve las anomalías nuevas (lista vacía casi siempre)."""
    if evento.tipo not in TIPOS_OPERACION:
        return []
    datos = datos_de(evento.original)
    tipo = tipo_actividad(evento.tipo, datos)
    if tipo is None:
        return []
    usuario_id = _uuid(datos.get('usuarioId'))
    if usuario_id is None:
        log.info('Evento %s (%s) sin usuarioId válido; no se evalúa', evento.event_id, evento.tipo)
        return []
    with transaction.atomic():
        _, nuevo = ActividadOperacion.objects.get_or_create(event_id=evento.event_id, defaults={
            'usuario_id': usuario_id,
            'orden_id': _uuid(datos.get('ordenId')),
            'tipo': tipo,
            'ticker': str(datos.get('ticker') or '')[:15],
            'monto': monto_de(tipo, datos),
            'ocurrido_en': evento.ocurrido_en,
        })
        if not nuevo:
            return []
        anomalias = []
        for codigo in sorted(REGLAS):
            config = configuracion(codigo)
            if not config.activa or tipo not in config.regla.tipos:
                continue
            hallazgo = config.regla.evaluar(usuario_id, evento.ocurrido_en, config.parametros)
            if hallazgo is None or _ya_marcada(usuario_id, config.regla, hallazgo):
                continue
            anomalias.append(_registrar(usuario_id, evento, config, hallazgo))
        return anomalias

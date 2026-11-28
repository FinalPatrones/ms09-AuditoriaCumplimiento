"""Actividad de un usuario frente al promedio de la plataforma (27-nov, UI-OFC-03, HU-51/53).

La base es ``actividad_operacion``, que el detector de anomalías llena con cada orden
creada, ejecución, cancelación del usuario, depósito y retiro (S6-07). El promedio de la
plataforma se calcula sobre los usuarios **con actividad** en el mismo periodo: comparar
contra todos los registrados diluiría la media con cuentas que nunca operan.

Las órdenes y su último estado salen de la cadena de auditoría (db06): si Elasticsearch no
responde, la actividad se entrega igual con ``ordenes = None``.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from elasticsearch import ApiError, TransportError

from auditoria.almacen import FiltroAuditoria, estado_de

from .models import ActividadOperacion, Anomalia, CasoFraude, Restriccion
from .reglas import CANCELACION_USUARIO, DEPOSITO, EJECUCIONES, ORDEN_CREADA, REGLAS, RETIRO
from .sobre import iso

log = logging.getLogger(__name__)

DIAS_DEFECTO, DIAS_MAXIMO = 30, 365
ESTADOS_FINALES = frozenset({'EJECUTADA', 'RECHAZADA', 'CANCELADA', 'EXPIRADA'})
MAXIMO_EVENTOS_ORDENES = 500
MAXIMO_ORDENES = 50
MAXIMO_ANOMALIAS = 20
TOP_TICKERS = 5
CENTAVOS = Decimal('0.01')

# Métricas y su forma de cálculo (todas sobre ``actividad_operacion``).
METRICAS = ('ordenes', 'ejecuciones', 'montoEjecutado', 'cancelaciones', 'depositos', 'montoDepositado',
            'retiros', 'montoRetirado', 'tickers', 'diasActivos')


@dataclass(frozen=True)
class Periodo:
    desde: datetime  # incluido
    hasta: datetime  # excluido

    @property
    def dias(self) -> int:
        return max(1, (self.hasta - self.desde).days)

    def a_json(self) -> dict:
        return {'desde': iso(self.desde), 'hasta': iso(self.hasta), 'dias': self.dias}


def ultimos_dias(dias: int, ahora: datetime) -> Periodo:
    """Los ``dias`` días completos que terminan hoy (UTC), hoy incluido."""
    fin = datetime.combine(ahora.astimezone(UTC).date() + timedelta(days=1), time.min, tzinfo=UTC)
    return Periodo(fin - timedelta(days=dias), fin)


def entre_fechas(desde: date, hasta: date) -> Periodo:
    """[desde 00:00 UTC, hasta + 1 día 00:00 UTC)."""
    return Periodo(datetime.combine(desde, time.min, tzinfo=UTC),
                   datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=UTC))


def _decimal(valor) -> str:
    return str(Decimal(valor or 0).quantize(CENTAVOS))


def _agregados():
    return {
        'ordenes': Count('event_id', filter=Q(tipo=ORDEN_CREADA)),
        'ejecuciones': Count('event_id', filter=Q(tipo__in=EJECUCIONES)),
        'montoEjecutado': Sum('monto', filter=Q(tipo__in=EJECUCIONES)),
        'cancelaciones': Count('event_id', filter=Q(tipo=CANCELACION_USUARIO)),
        'depositos': Count('event_id', filter=Q(tipo=DEPOSITO)),
        'montoDepositado': Sum('monto', filter=Q(tipo=DEPOSITO)),
        'retiros': Count('event_id', filter=Q(tipo=RETIRO)),
        'montoRetirado': Sum('monto', filter=Q(tipo=RETIRO)),
    }


def _del_periodo(periodo: Periodo):
    return ActividadOperacion.objects.filter(ocurrido_en__gte=periodo.desde, ocurrido_en__lt=periodo.hasta)


def _dias_activos(consulta) -> int:
    return consulta.annotate(dia=TruncDate('ocurrido_en', tzinfo=UTC)).values('usuario_id', 'dia').distinct().count()


def _tickers(consulta) -> int:
    return consulta.exclude(ticker='').values('usuario_id', 'ticker').distinct().count()


def metricas(consulta) -> dict:
    """Totales de una consulta de ``actividad_operacion`` (montos con 2 decimales, como texto)."""
    crudo = consulta.aggregate(**_agregados())
    resultado = {clave: (_decimal(valor) if clave.startswith('monto') else valor) for clave, valor in crudo.items()}
    resultado['tickers'] = _tickers(consulta)
    resultado['diasActivos'] = _dias_activos(consulta)
    return resultado


def promedio(totales: dict, usuarios: int) -> dict:
    """Promedio por usuario activo: los conteos con 2 decimales, como los montos."""
    if usuarios == 0:
        return {clave: '0.00' for clave in METRICAS}
    return {clave: _decimal(Decimal(str(totales[clave])) / usuarios) for clave in METRICAS}


def factores(usuario: dict, prom: dict) -> dict:
    """Cuántas veces el promedio es cada métrica del usuario (None si el promedio es 0)."""
    salida = {}
    for clave in METRICAS:
        base = Decimal(str(prom[clave]))
        salida[clave] = None if base == 0 else float((Decimal(str(usuario[clave])) / base).quantize(CENTAVOS))
    return salida


def plataforma(periodo: Periodo) -> tuple[dict, int]:
    """Totales de toda la plataforma y cuántos usuarios tuvieron actividad."""
    consulta = _del_periodo(periodo)
    return metricas(consulta), consulta.values('usuario_id').distinct().count()


def _serie(periodo: Periodo, usuario_id: uuid.UUID, usuarios_activos: int) -> list[dict]:
    """Por día: lo del usuario y el promedio de órdenes por usuario activo de la plataforma."""
    por_dia = {}
    filas = (_del_periodo(periodo).annotate(dia=TruncDate('ocurrido_en', tzinfo=UTC)).values('dia')
             .annotate(ordenesPlataforma=Count('event_id', filter=Q(tipo=ORDEN_CREADA)),
                       ordenes=Count('event_id', filter=Q(tipo=ORDEN_CREADA, usuario_id=usuario_id)),
                       ejecuciones=Count('event_id', filter=Q(tipo__in=EJECUCIONES, usuario_id=usuario_id)),
                       monto=Sum('monto', filter=Q(tipo__in=EJECUCIONES, usuario_id=usuario_id))))
    for fila in filas:
        por_dia[fila['dia']] = fila
    serie = []
    dia = periodo.desde.date()
    while dia < periodo.hasta.date():
        fila = por_dia.get(dia, {})
        plataforma_dia = Decimal(fila.get('ordenesPlataforma', 0))
        serie.append({
            'dia': dia.isoformat(),
            'ordenes': fila.get('ordenes', 0),
            'ejecuciones': fila.get('ejecuciones', 0),
            'montoEjecutado': _decimal(fila.get('monto')),
            'promedioOrdenesPlataforma': _decimal(plataforma_dia / usuarios_activos) if usuarios_activos else '0.00',
        })
        dia += timedelta(days=1)
    return serie


def _top_tickers(consulta) -> list[dict]:
    filas = (consulta.exclude(ticker='').values('ticker').annotate(operaciones=Count('event_id'))
             .order_by('-operaciones', 'ticker')[:TOP_TICKERS])
    return [{'ticker': f['ticker'], 'operaciones': f['operaciones']} for f in filas]


def ordenes_de(almacen, usuario_id: uuid.UUID, periodo: Periodo) -> list[dict] | None:
    """Órdenes del usuario en el periodo con su último estado conocido en la cadena."""
    try:
        registros = almacen.buscar(FiltroAuditoria(usuario_id=str(usuario_id), desde=periodo.desde,
                                                   hasta=periodo.hasta), MAXIMO_EVENTOS_ORDENES)
    except (ApiError, TransportError) as exc:
        log.warning('db06 no disponible para las órdenes del usuario: %s', exc)
        return None
    ordenes: dict[str, dict] = {}
    # ``buscar`` devuelve del más reciente al más antiguo: el primero que dice un estado es el último.
    for r in registros:
        orden_id = r.get('ordenId')
        if not orden_id:
            continue
        orden = ordenes.setdefault(orden_id, {'ordenId': orden_id, 'ticker': r.get('ticker'), 'estado': None,
                                              'ultimoEvento': r.get('tipo'), 'actualizadaEn': r.get('ocurridoEn'),
                                              'eventos': 0})
        orden['eventos'] += 1
        orden['ticker'] = orden['ticker'] or r.get('ticker')
        if orden['estado'] is None:
            orden['estado'] = estado_de(r)
    lista = list(ordenes.values())[:MAXIMO_ORDENES]
    for orden in lista:
        orden['abierta'] = orden['estado'] not in ESTADOS_FINALES
    return lista


def _anomalias(usuario_id: uuid.UUID, periodo: Periodo) -> dict:
    consulta = Anomalia.objects.filter(usuario_id=usuario_id, detectada_en__gte=periodo.desde,
                                       detectada_en__lt=periodo.hasta)
    por_estado = {f['estado']: f['n'] for f in consulta.values('estado').annotate(n=Count('id'))}
    recientes = [{
        'id': str(a.id), 'regla': a.regla, 'nombreRegla': REGLAS[a.regla].nombre if a.regla in REGLAS else a.regla,
        'estado': a.estado, 'detectadaEn': iso(a.detectada_en), 'explicacion': a.explicacion,
    } for a in consulta.order_by('-detectada_en')[:MAXIMO_ANOMALIAS]]
    return {'total': sum(por_estado.values()), 'porEstado': por_estado, 'recientes': recientes}


def _caso(usuario_id: uuid.UUID) -> dict | None:
    caso = (CasoFraude.objects.filter(usuario_id=usuario_id)
            .order_by('-abierto_en').first())
    if caso is None:
        return None
    return {'id': str(caso.id), 'numero': caso.numero, 'estado': caso.estado, 'activo': caso.activo,
            'abiertoEn': iso(caso.abierto_en)}


def de_usuario(usuario_id: uuid.UUID, periodo: Periodo, almacen) -> dict:
    """Ficha de actividad del usuario investigado (UI-OFC-03)."""
    # pylint: disable-next=import-outside-toplevel  # views importa los modelos; evita el ciclo
    from .views import a_json as restriccion_json
    del_usuario = _del_periodo(periodo).filter(usuario_id=usuario_id)
    suyas = metricas(del_usuario)
    totales, activos = plataforma(periodo)
    prom = promedio(totales, activos)
    vigente = Restriccion.objects.filter(usuario_id=usuario_id, levantada_en__isnull=True).first()
    ordenes = ordenes_de(almacen, usuario_id, periodo)
    return {
        'usuarioId': str(usuario_id),
        'periodo': periodo.a_json(),
        'usuario': suyas,
        'promedioPlataforma': prom,
        'factores': factores(suyas, prom),
        'usuariosActivos': activos,
        'serie': _serie(periodo, usuario_id, activos),
        'tickers': _top_tickers(del_usuario),
        'ordenes': ordenes,
        'ordenesAbiertas': None if ordenes is None else sum(1 for o in ordenes if o['abierta']),
        'trazaParcial': ordenes is None,
        'anomalias': _anomalias(usuario_id, periodo),
        'restriccion': restriccion_json(vigente) if vigente else None,
        'casoFraude': _caso(usuario_id),
    }

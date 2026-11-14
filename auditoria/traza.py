"""Trazabilidad completa de una orden (S6-06, AUD-172, HU-49, CU-23).

Reconstruye qué pasó con una orden a partir de los registros de la cadena que llevan su
``ordenId``: creación, validación (confirmación y reserva), envío al broker, ejecución
(total o parcial) o su final (rechazo, cancelación, vencimiento, revisión). Agrega las
condiciones de mercado de cada paso (si se encoló con el mercado cerrado, precios de
referencia y de ejecución) y los eventos del mercado de la orden mientras estuvo viva
(aperturas, cierres y cambios de horario).

Es una función pura sobre registros ya leídos: no consulta Elasticsearch.
"""

from datetime import datetime

from .almacen import estado_de

CREACION = 'CREACION'
VALIDACION = 'VALIDACION'
ENVIO = 'ENVIO'
EJECUCION = 'EJECUCION'
REVISION = 'REVISION'
RECHAZO = 'RECHAZO'
CANCELACION = 'CANCELACION'
OTRO = 'OTRO'

# Orden lógico de las etapas: desempata eventos con la misma fecha (la confirmación y la
# creación salen de la misma transacción de ms04 y pueden encadenarse al revés).
ORDEN_ETAPAS = (CREACION, VALIDACION, ENVIO, EJECUCION, REVISION, RECHAZO, CANCELACION, OTRO)
HITOS = (CREACION, VALIDACION, ENVIO, EJECUCION)

ETAPA_POR_TIPO = {
    'OrdenCreada': CREACION,
    'OrdenFirmada': VALIDACION,
    'OrdenLista': ENVIO,
    'OrdenEjecucionParcial': EJECUCION,
    'OrdenEjecutada': EJECUCION,
    'OrdenRechazada': RECHAZO,
    'OrdenCancelada': CANCELACION,
}
ETAPA_POR_ESTADO = {
    'PENDIENTE': VALIDACION,
    'FIRMADA_COMISIONISTA': VALIDACION,
    'ENVIADA': ENVIO,
    'EN_EJECUCION': EJECUCION,
    'EJECUTADA': EJECUCION,
    'EN_REVISION': REVISION,
    'DETENIDA': REVISION,
    'RECHAZADA': RECHAZO,
    'FALLIDA': RECHAZO,
    'CANCELADA': CANCELACION,
    'EXPIRADA': CANCELACION,
}
ESTADOS_FINALES = frozenset({'EJECUTADA', 'RECHAZADA', 'FALLIDA', 'CANCELADA', 'EXPIRADA'})

# Datos de la orden que se toman del primer evento que los traiga (normalmente OrdenCreada).
CAMPOS_ORDEN = ('usuarioId', 'ticker', 'lado', 'tipoOrden', 'cantidad', 'moneda', 'mercadoCodigo',
                'vigencia', 'comisionistaId', 'requiereFirma')
# Condiciones de mercado y precios que trae cada evento.
CAMPOS_MERCADO = ('mercadoCodigo', 'encolada', 'expiraEn', 'precioLimite', 'precioStop', 'montoEstimado',
                  'comisionEstimada', 'precioEjecucion', 'cantidadEjecutada', 'cantidadAcumulada',
                  'cantidadPendiente', 'ejecutadaEn', 'liberarEn')
CAMPOS_DETALLE = ('estadoAnterior', 'estadoNuevo', 'actor', 'actorTipo', 'actorId', 'motivo', 'origen', 'codigo',
                  'ordenExternaId', 'ejecucionId', 'reservaId')


def etapa_de(registro: dict) -> str:
    tipo = registro.get('tipo', '')
    if tipo == 'OrdenEstadoCambiado':
        return ETAPA_POR_ESTADO.get(str((registro.get('evento') or {}).get('estadoNuevo')), OTRO)
    return ETAPA_POR_TIPO.get(tipo, OTRO)


def _datos(registro: dict) -> dict:
    evento = registro.get('evento') or {}
    anidados = evento.get('datos')
    return anidados if isinstance(anidados, dict) else evento


def _tomar(datos: dict, campos: tuple[str, ...]) -> dict:
    return {campo: datos[campo] for campo in campos if datos.get(campo) is not None}


def _momento(registro: dict) -> datetime:
    return datetime.fromisoformat(registro['ocurridoEn'])


def _clave(registro: dict) -> tuple:
    return _momento(registro), ORDEN_ETAPAS.index(etapa_de(registro)), registro['secuencia']


def ventana(registros: list[dict]) -> tuple[datetime, datetime] | None:
    if not registros:
        return None
    momentos = [_momento(r) for r in registros]
    return min(momentos), max(momentos)


def mercado(registros: list[dict]) -> str | None:
    for registro in registros:
        codigo = _datos(registro).get('mercadoCodigo')
        if codigo:
            return str(codigo).upper()
    return None


def armar(orden_id: str, registros: list[dict], eventos_mercado: list[dict] | None = None) -> dict:
    """La traza de la orden. ``registros`` son los de su ``ordenId`` (cualquier orden)."""
    ordenados = sorted(registros, key=_clave)
    orden: dict = {'ordenId': orden_id}
    for registro in ordenados:
        for campo, valor in _tomar(_datos(registro), CAMPOS_ORDEN).items():
            orden.setdefault(campo, valor)

    etapas = []
    estado = None
    for registro in ordenados:
        datos = _datos(registro)
        estado = estado_de(registro) or estado
        etapas.append({
            'etapa': etapa_de(registro),
            'tipo': registro['tipo'],
            'ocurridoEn': registro['ocurridoEn'],
            'secuencia': registro['secuencia'],
            'eventId': registro['eventId'],
            'productor': registro.get('productor'),
            'estado': estado_de(registro),
            'detalle': _tomar(datos, CAMPOS_DETALLE),
            'mercado': _tomar(datos, CAMPOS_MERCADO),
            'hash': registro.get('hash'),
        })

    presentes = {e['etapa'] for e in etapas}
    limites = ventana(ordenados)
    return {
        'orden': orden,
        'estadoActual': estado,
        'finalizada': estado in ESTADOS_FINALES,
        'hitos': {hito.lower(): hito in presentes for hito in HITOS},
        'desde': limites[0].isoformat().replace('+00:00', 'Z') if limites else None,
        'hasta': limites[1].isoformat().replace('+00:00', 'Z') if limites else None,
        'etapas': etapas,
        'condicionesMercado': [
            {
                'tipo': r['tipo'],
                'ocurridoEn': r['ocurridoEn'],
                'secuencia': r['secuencia'],
                'detalle': {k: v for k, v in _datos(r).items()
                            if k not in ('eventId', 'tipo', 'version', 'productor', 'ocurridoEn')},
            }
            for r in sorted(eventos_mercado or [], key=lambda r: r['secuencia'])
        ],
    }

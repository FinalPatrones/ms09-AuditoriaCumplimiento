"""API de auditoría (S5-03) para el oficial de cumplimiento (UI-OFC-02).

inf01 publica ``/api/auditoria/*`` → ``/auditoria/*`` después de validar el JWT con
ms01 y entrega ``X-Usuario-Id`` y ``X-Usuario-Roles``. Solo lee: el registro no se
modifica desde la API (separación de funciones).

- ``GET /auditoria/eventos?limite=50&antes=<secuencia>``: registros más recientes
  primero; ``siguiente`` es el valor de ``antes`` para la página siguiente.
- ``GET /auditoria/cadena/verificacion``: recorre la cadena y dice si está íntegra o
  dónde se rompió.

Los filtros (usuario, fechas, tipo, activo) y la traza de una orden son S6-06.
"""

import logging
from datetime import UTC, datetime
from functools import wraps

from django.http import JsonResponse
from django.views.decorators.http import require_GET
from elasticsearch import ApiError, TransportError

from .almacen import AlmacenAuditoria
from .cadena import verificar

log = logging.getLogger(__name__)

ROL_CUMPLIMIENTO = 'OFICIAL_CUMPLIMIENTO'
LIMITE_DEFECTO = 50
LIMITE_MAXIMO = 200

# Campos del registro que ve el frontend (todo el registro, incluido el evento original).
CAMPOS_PUBLICOS = (
    'secuencia', 'eventId', 'tipo', 'productor', 'version', 'ocurridoEn', 'registradoEn',
    'usuarioId', 'ordenId', 'ticker', 'evento', 'hashAnterior', 'hash',
)


def _error(estado: int, codigo: str, mensaje: str) -> JsonResponse:
    return JsonResponse({'error': codigo, 'mensaje': mensaje}, status=estado)


def solo_cumplimiento(vista):
    @wraps(vista)
    def envuelta(request, *args, **kwargs):
        if not request.headers.get('X-Usuario-Id'):
            return _error(401, 'NO_AUTENTICADO', 'Falta la sesión.')
        roles = {rol.strip() for rol in request.headers.get('X-Usuario-Roles', '').split(',')}
        if ROL_CUMPLIMIENTO not in roles:
            return _error(403, 'SIN_PERMISO', 'Solo el oficial de cumplimiento consulta la auditoría.')
        try:
            return vista(request, *args, **kwargs)
        except (ApiError, TransportError) as exc:
            log.warning('db06 no disponible: %s', exc)
            return _error(503, 'AUDITORIA_NO_DISPONIBLE', 'El registro de auditoría no está disponible.')
    return envuelta


def _entero(valor: str | None, minimo: int, maximo: int | None = None) -> int | None:
    if valor is None or valor == '':
        return None
    numero = int(valor)
    if numero < minimo or (maximo is not None and numero > maximo):
        raise ValueError(valor)
    return numero


def almacen() -> AlmacenAuditoria:
    return AlmacenAuditoria.desde_settings()


@require_GET
@solo_cumplimiento
def eventos(request):
    try:
        limite = _entero(request.GET.get('limite'), 1, LIMITE_MAXIMO) or LIMITE_DEFECTO
        antes = _entero(request.GET.get('antes'), 1)
    except ValueError:
        return _error(400, 'PARAMETRO_INVALIDO', f'limite va de 1 a {LIMITE_MAXIMO} y antes es una secuencia (≥ 1).')
    registros = almacen().recientes(limite, antes)
    siguiente = registros[-1]['secuencia'] if len(registros) == limite and registros[-1]['secuencia'] > 1 else None
    return JsonResponse({
        'eventos': [{campo: r[campo] for campo in CAMPOS_PUBLICOS if campo in r} for r in registros],
        'siguiente': siguiente,
    })


@require_GET
@solo_cumplimiento
def verificacion(request):
    resultado = verificar(almacen().recorrer())
    ruptura = resultado.ruptura
    return JsonResponse({
        'integra': resultado.integra,
        'revisados': resultado.revisados,
        'ultimaSecuencia': resultado.ultima.secuencia if resultado.ultima else None,
        'ultimoHash': resultado.ultima.hash if resultado.ultima else None,
        'ruptura': None if ruptura is None else {
            'secuencia': ruptura.secuencia,
            'eventId': ruptura.event_id,
            'motivo': ruptura.motivo,
        },
        'verificadoEn': datetime.now(UTC).isoformat().replace('+00:00', 'Z'),
    })

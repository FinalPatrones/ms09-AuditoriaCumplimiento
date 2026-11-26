"""API de auditoría (S5-03, S6-06) para cumplimiento (UI-OFC-02).

inf01 publica ``/api/auditoria/*`` → ``/auditoria/*`` después de validar el JWT con
ms01 y entrega ``X-Usuario-Id`` y ``X-Usuario-Roles``. Solo lee: el registro no se
modifica desde la API (separación de funciones).

- ``GET /auditoria/eventos?limite=50&antes=<secuencia>``: registros más recientes
  primero; ``siguiente`` es el valor de ``antes`` para la página siguiente. Filtros
  combinables (S6-06): ``usuario``, ``orden``, ``ticker`` (activo), ``tipo`` (uno o
  varios separados por coma), ``estado`` (de la orden) y ``desde``/``hasta`` (fecha
  ``AAAA-MM-DD`` o instante ISO 8601; ``hasta`` con solo fecha incluye todo ese día).
- ``GET /auditoria/ordenes/{id}/traza``: trazabilidad completa de una orden (S6-06).
- ``GET /auditoria/cadena/verificacion``: recorre la cadena y dice si está íntegra o
  dónde se rompió.

Acceso (RBAC): consultan el oficial de cumplimiento (rol legal) y el administrador; el
rol decide *quién* entra, no *qué* datos personales ve. Desde S7-06 la respuesta solo
expone la **cédula** del usuario como dato personal; el resto de PII y los secretos se
ocultan por diseño para todos los roles (``privacidad.sanitizar``), en los campos
estructurados y dentro del ``evento`` serializado.
"""

import logging
import re
import uuid
from datetime import UTC, date, datetime, time, timedelta
from functools import wraps

from django.http import JsonResponse
from django.views.decorators.http import require_GET
from elasticsearch import ApiError, TransportError

from . import traza
from .almacen import AlmacenAuditoria, FiltroAuditoria
from .cadena import verificar
from .identidad_ms01 import ResolutorCedulas
from .privacidad import sanitizar

log = logging.getLogger(__name__)

ROL_CUMPLIMIENTO = 'OFICIAL_CUMPLIMIENTO'
# También consulta la auditoría para soporte operativo (mismo contrato de datos: S7-06).
ROL_ADMINISTRADOR = 'ADMINISTRADOR'
# Único dato personal que la API expone del usuario (S7-06).
DATO_PERSONAL_VISIBLE = 'cedula'
MAXIMO_TIPOS = 10
PATRON_TIPO = re.compile(r'^[A-Za-z][A-Za-z0-9]{1,59}$')
PATRON_TICKER = re.compile(r'^[A-Z0-9][A-Z0-9.\-]{0,14}$')
PATRON_ESTADO = re.compile(r'^[A-Z][A-Z_]{1,39}$')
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
    """RBAC: solo el oficial de cumplimiento o el administrador consultan la auditoría.

    El rol decide el acceso, no los datos: desde S7-06 ambos reciben el mismo contrato,
    con solo la cédula como dato personal (``_publico`` sanitiza siempre)."""
    @wraps(vista)
    def envuelta(request, *args, **kwargs):
        if not request.headers.get('X-Usuario-Id'):
            return _error(401, 'NO_AUTENTICADO', 'Falta la sesión.')
        roles = {rol.strip() for rol in request.headers.get('X-Usuario-Roles', '').split(',')}
        if not roles & {ROL_CUMPLIMIENTO, ROL_ADMINISTRADOR}:
            return _error(403, 'SIN_PERMISO',
                          'Solo el oficial de cumplimiento o el administrador consultan la auditoría.')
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


def _uuid(valor: str | None) -> str | None:
    if not valor:
        return None
    return str(uuid.UUID(valor))


def _momento(valor: str | None, fin_de_dia: bool) -> datetime | None:
    """``AAAA-MM-DD`` (00:00 UTC; con ``fin_de_dia``, 00:00 del día siguiente) o ISO 8601 con zona."""
    if not valor:
        return None
    if len(valor) == 10:
        dia = date.fromisoformat(valor)
        return datetime.combine(dia + timedelta(days=1 if fin_de_dia else 0), time.min, tzinfo=UTC)
    momento = datetime.fromisoformat(valor)
    if momento.tzinfo is None:
        raise ValueError(valor)
    return momento.astimezone(UTC)


def _con_patron(valor: str | None, patron: re.Pattern, mayusculas: bool = False) -> str | None:
    if not valor:
        return None
    valor = valor.strip().upper() if mayusculas else valor.strip()
    if not patron.match(valor):
        raise ValueError(valor)
    return valor


def _filtro(parametros) -> tuple[FiltroAuditoria | None, dict[str, str]]:
    """Lee los filtros; devuelve los campos inválidos con su explicación."""
    errores: dict[str, str] = {}
    valores: dict = {}
    lectores = {
        'usuario': ('usuario_id', _uuid, 'UUID del usuario'),
        'orden': ('orden_id', _uuid, 'UUID de la orden'),
        'ticker': ('ticker', lambda v: _con_patron(v, PATRON_TICKER, True), 'símbolo del activo (p. ej. AAPL)'),
        'estado': ('estado', lambda v: _con_patron(v, PATRON_ESTADO, True), 'estado en mayúsculas (p. ej. EJECUTADA)'),
        'desde': ('desde', lambda v: _momento(v, False), 'fecha AAAA-MM-DD o instante ISO 8601 con zona'),
        'hasta': ('hasta', lambda v: _momento(v, True), 'fecha AAAA-MM-DD o instante ISO 8601 con zona'),
    }
    for parametro, (campo, leer, ayuda) in lectores.items():
        try:
            valores[campo] = leer(parametros.get(parametro))
        except ValueError:
            errores[parametro] = ayuda
    tipos = tuple(t.strip() for t in parametros.get('tipo', '').split(',') if t.strip())
    if len(tipos) > MAXIMO_TIPOS or not all(PATRON_TIPO.match(t) for t in tipos):
        errores['tipo'] = f'hasta {MAXIMO_TIPOS} tipos de evento separados por coma (p. ej. OrdenCreada)'
    if not errores and valores['desde'] and valores['hasta'] and valores['desde'] >= valores['hasta']:
        errores['hasta'] = 'debe ser posterior a desde'
    if errores:
        return None, errores
    return FiltroAuditoria(tipos=tipos, **valores), {}


def _publico(registro: dict, cedulas: ResolutorCedulas | None = None) -> dict:
    """Proyecta el registro a los campos públicos y lo sanitiza (S7-06): solo la cédula
    queda visible como dato personal; el resto de PII y los secretos salen como ``***``,
    incluido el payload ``evento`` serializado, a cualquier profundidad.

    Si se pasa ``cedulas``, se añade la cédula del usuario del registro (resuelta a ms01 por
    su ``usuarioId``) en el campo ``cedula``. Se agrega DESPUÉS de sanitizar, en una clave
    propia, para no depender de que el valor atraviese el sanitizador."""
    visible = {campo: registro[campo] for campo in CAMPOS_PUBLICOS if campo in registro}
    publico = sanitizar(visible)
    if cedulas is not None and registro.get('usuarioId'):
        cedula = cedulas.cedula(registro['usuarioId'])
        if cedula:
            publico['cedula'] = cedula
    return publico


@require_GET
@solo_cumplimiento
def eventos(request):
    try:
        limite = _entero(request.GET.get('limite'), 1, LIMITE_MAXIMO) or LIMITE_DEFECTO
        antes = _entero(request.GET.get('antes'), 1)
    except ValueError:
        return _error(400, 'PARAMETRO_INVALIDO', f'limite va de 1 a {LIMITE_MAXIMO} y antes es una secuencia (≥ 1).')
    filtro, errores = _filtro(request.GET)
    if filtro is None:
        return JsonResponse({'error': 'PARAMETRO_INVALIDO', 'mensaje': 'Revise los filtros.', 'campos': errores},
                            status=400)
    registros = almacen().buscar(filtro, limite, antes)
    siguiente = registros[-1]['secuencia'] if len(registros) == limite and registros[-1]['secuencia'] > 1 else None
    with ResolutorCedulas() as cedulas:
        eventos_publicos = [_publico(r, cedulas) for r in registros]
    return JsonResponse({
        'eventos': eventos_publicos,
        'siguiente': siguiente,
        # Compatibilidad: el contrato sigue trayendo datosCompletos. Desde S7-06 los datos
        # personales se restringen para todos los roles (solo la cédula), así que es False.
        'datosCompletos': False,
        'datoPersonalVisible': DATO_PERSONAL_VISIBLE,
    })


@require_GET
@solo_cumplimiento
def traza_orden(request, orden_id):
    orden = str(orden_id)
    fuente = almacen()
    registros = fuente.de_orden(orden)
    if not registros:
        return _error(404, 'ORDEN_SIN_EVENTOS', 'No hay eventos registrados para esa orden.')
    codigo, limites = traza.mercado(registros), traza.ventana(registros)
    eventos_mercado = fuente.de_mercado(codigo, *limites) if codigo and limites else []
    resultado = traza.armar(orden, registros, eventos_mercado)
    # Sanitiza toda la traza (orden, etapas, condiciones de mercado) para todos los roles:
    # solo la cédula queda visible como dato personal (S7-06).
    resultado = sanitizar(resultado)
    with ResolutorCedulas() as cedulas:
        resultado['eventos'] = [_publico(r, cedulas) for r in registros]
        # La cédula del usuario de la orden, para la ficha de la traza.
        usuario_orden = (resultado.get('orden') or {}).get('usuarioId')
        if usuario_orden:
            cedula = cedulas.cedula(usuario_orden)
            if cedula:
                resultado['orden']['cedula'] = cedula
    resultado['datosCompletos'] = False
    resultado['datoPersonalVisible'] = DATO_PERSONAL_VISIBLE
    return JsonResponse(resultado)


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

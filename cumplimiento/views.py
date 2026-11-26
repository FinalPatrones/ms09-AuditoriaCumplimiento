"""API de restricciones (S5-16) para el administrador y el oficial de cumplimiento.

inf01 publica ``/api/cumplimiento/*`` → ``/cumplimiento/*`` después de validar el JWT con
ms01 y entrega ``X-Usuario-Id`` y ``X-Usuario-Roles`` (borra las que mande el cliente).

- ``GET  /cumplimiento/usuarios/{id}/restriccion``: la restricción vigente (404 si no hay).
- ``POST /cumplimiento/usuarios/{id}/restringir`` ``{motivo, horas}``: 201.
- ``POST /cumplimiento/usuarios/{id}/levantar-restriccion`` ``{motivo?}``: 200.

El cambio de estado en ms01 es asíncrono (outbox → /critico → ms01): la respuesta dice
que la restricción quedó registrada y su evento en cola, no que ms01 ya la aplicó.
"""

import json
import uuid
from functools import wraps

from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from . import restricciones
from .models import Restriccion
from .sobre import iso

# El acta de la reunión 3 (5-nov) pide que sea el administrador quien levante la
# restricción; el catálogo se la da al oficial de cumplimiento (CU-21). Ambos pueden.
ROLES_RESTRICCION = frozenset({'ADMINISTRADOR', 'OFICIAL_CUMPLIMIENTO'})


def _error(estado: int, codigo: str, mensaje: str, **extra) -> JsonResponse:
    return JsonResponse({'error': codigo, 'mensaje': mensaje, **extra}, status=estado)


def _uuid(valor: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(valor) if valor else None
    except ValueError:
        return None


def con_rol_restriccion(vista):
    @wraps(vista)
    def envuelta(request, *args, **kwargs):
        actor = _uuid(request.headers.get('X-Usuario-Id'))
        if actor is None:
            return _error(401, 'NO_AUTENTICADO', 'Falta la sesión.')
        roles = {rol.strip() for rol in request.headers.get('X-Usuario-Roles', '').split(',')}
        if not roles & ROLES_RESTRICCION:
            return _error(403, 'SIN_PERMISO',
                          'Solo el administrador o el oficial de cumplimiento gestionan restricciones.')
        request.actor_id = actor
        return vista(request, *args, **kwargs)
    return envuelta


def _cuerpo(request) -> dict | None:
    if not request.body:
        return {}
    try:
        datos = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return None
    return datos if isinstance(datos, dict) else None


def a_json(r: Restriccion) -> dict:
    return {
        'id': str(r.id),
        'usuarioId': str(r.usuario_id),
        'origen': r.origen,
        'motivo': r.motivo,
        'horas': r.horas,
        'restringidaPor': str(r.restringida_por) if r.restringida_por else None,
        'restringidaEn': iso(r.restringida_en),
        'venceEn': iso(r.vence_en) if r.vence_en else None,
        # Vencida no es levantada: espera a que el administrador la levante. La de fraude
        # (S7-08) no vence: dura hasta que se descarte el caso.
        'vencida': r.vigente and r.vence_en is not None and timezone.now() >= r.vence_en,
        'vigente': r.vigente,
        'eventoRestriccion': str(r.evento_restriccion),
        'levantadaEn': iso(r.levantada_en) if r.levantada_en else None,
        'levantadaPor': str(r.levantada_por) if r.levantada_por else None,
        'motivoLevantamiento': r.motivo_levantamiento or None,
        'eventoLevantamiento': str(r.evento_levantamiento) if r.evento_levantamiento else None,
    }


@require_GET
@con_rol_restriccion
def restriccion(request, usuario_id):
    actual = restricciones.vigente(usuario_id)
    if actual is None:
        return _error(404, 'SIN_RESTRICCION', 'El usuario no tiene una restricción vigente en ms09.')
    return JsonResponse(a_json(actual))


@csrf_exempt
@require_POST
@con_rol_restriccion
def restringir(request, usuario_id):
    datos = _cuerpo(request)
    if datos is None:
        return _error(400, 'CUERPO_INVALIDO', 'El cuerpo debe ser un objeto JSON.')
    try:
        nueva = restricciones.restringir(usuario_id, datos.get('motivo'), datos.get('horas'), request.actor_id)
    except restricciones.DatosInvalidos as exc:
        return _error(400, 'DATOS_INVALIDOS', 'Revise los campos.', campos=exc.campos)
    except restricciones.YaRestringido as exc:
        return _error(409, 'YA_RESTRINGIDO', 'El usuario ya tiene una restricción vigente.',
                      restriccion=a_json(exc.restriccion))
    return JsonResponse(a_json(nueva), status=201)


@csrf_exempt
@require_POST
@con_rol_restriccion
def levantar_restriccion(request, usuario_id):
    datos = _cuerpo(request)
    if datos is None:
        return _error(400, 'CUERPO_INVALIDO', 'El cuerpo debe ser un objeto JSON.')
    try:
        hecho = restricciones.levantar(usuario_id, datos.get('motivo'), request.actor_id)
    except restricciones.DatosInvalidos as exc:
        return _error(400, 'DATOS_INVALIDOS', 'Revise los campos.', campos=exc.campos)
    return JsonResponse({
        'usuarioId': str(hecho.usuario_id),
        'eventId': str(hecho.event_id),
        'levantadaEn': iso(hecho.levantada_en),
        'restriccion': a_json(hecho.restriccion) if hecho.restriccion else None,
    })

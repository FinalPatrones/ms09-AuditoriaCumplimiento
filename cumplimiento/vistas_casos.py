"""API de casos de fraude (S7-08, AUD-312).

inf01 publica ``/api/cumplimiento/*`` → ``/cumplimiento/*`` con ``X-Usuario-Id`` y
``X-Usuario-Roles``. Permisos:

- **Consultar:** oficial de cumplimiento (auditoría), administrador y junta directiva.
- **Abrir, anotar y cambiar el estado:** oficial de cumplimiento y administrador. La junta
  directiva solo consulta.

Endpoints:

- ``GET  /cumplimiento/casos-fraude?estado&usuario&fraudulentos&limite&pagina``: casos, el
  más reciente primero, con el resumen por estado.
- ``POST /cumplimiento/casos-fraude`` ``{usuarioId, resumen, anomalias?}``: abre el caso (201).
- ``GET  /cumplimiento/casos-fraude/{id}``: el caso con sus anomalías y su historial.
- ``POST /cumplimiento/casos-fraude/{id}/acciones`` ``{tipo, estado?, nota?, anomaliaId?}``:
  ``NOTA``, ``CAMBIO_ESTADO`` o ``VINCULAR_ANOMALIA`` (201 con el caso actualizado).
- ``GET  /cumplimiento/usuarios/{id}/fraude``: si el usuario está marcado como fraudulento
  y su caso activo, para la ficha del usuario.

Del usuario se muestra la cédula (S7-06) y, solo en el detalle de un caso, su nombre
completo (ambos resueltos en ms01 al consultar; el nombre no se guarda en db06).
"""

import uuid

from django.core.paginator import EmptyPage, Paginator
from django.db.models import Count
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import casos
from .models import AccionCaso, Anomalia, CasoFraude
from .sobre import iso
from .views import a_json as restriccion_json
from .vistas_anomalias import (
    ADMINISTRADOR,
    LIMITE_DEFECTO,
    LIMITE_MAXIMO,
    OFICIAL,
    _cuerpo,
    _entero,
    _error,
    anomalia_json,
    con_roles,
)

JUNTA = 'JUNTA_DIRECTIVA'
GESTIONAN = frozenset({OFICIAL, ADMINISTRADOR})
ACCIONES = ('NOTA', 'CAMBIO_ESTADO', 'VINCULAR_ANOMALIA')


def accion_json(a: AccionCaso) -> dict:
    return {
        'id': str(a.id),
        'tipo': a.tipo,
        'actorId': str(a.actor_id) if a.actor_id else None,
        'actorRoles': [r for r in a.actor_roles.split(',') if r],
        'sistema': a.actor_id is None,
        'estadoAnterior': a.estado_anterior or None,
        'estadoNuevo': a.estado_nuevo or None,
        'detalle': a.detalle or None,
        'anomaliaId': str(a.anomalia_id) if a.anomalia_id else None,
        'eventoId': str(a.evento),
        'creadaEn': iso(a.creada_en),
    }


def caso_json(c: CasoFraude, detalle: bool = False,
              cedulas: 'casos.ResolutorCedulas | None' = None) -> dict:
    # La cédula se tomó de la columna congelada al abrir el caso, pero los casos abiertos
    # antes de resolver contra ms01 la tienen vacía. Si falta, se resuelve al momento (ms01),
    # así los casos viejos también la muestran (S7-06).
    if cedulas is None:
        cedulas = casos.ResolutorCedulas()
    numero_documento = c.numero_documento or cedulas.cedula(c.usuario_id)
    datos = {
        'id': str(c.id),
        'numero': c.numero,
        'usuarioId': str(c.usuario_id),
        'numeroDocumento': numero_documento or None,
        'origen': c.origen,
        'resumen': c.resumen,
        'estado': c.estado,
        'fraudulento': c.estado == CasoFraude.Estado.CONFIRMADO,
        'abiertoPor': str(c.abierto_por) if c.abierto_por else None,
        'abiertoEn': iso(c.abierto_en),
        'actualizadoEn': iso(c.actualizado_en),
        'cerradoEn': iso(c.cerrado_en) if c.cerrado_en else None,
        'totalAnomalias': getattr(c, 'total_anomalias', None),
        'restriccion': restriccion_json(c.restriccion) if c.restriccion else None,
        'transiciones': list(casos.TRANSICIONES[c.estado]),
    }
    if detalle:
        # El nombre solo va en el detalle (una llamada a ms01 por caso, no por fila de la lista).
        datos['nombre'] = casos.nombre_de(c.usuario_id) or None
        anomalias =c.anomalias.select_related('restriccion').order_by('-detectada_en')
        datos['anomalias'] = [anomalia_json(a, cedulas) for a in anomalias]
        datos['totalAnomalias'] = len(datos['anomalias'])
        datos['historial'] = [accion_json(a) for a in c.acciones.all()]
    return datos


def _puede_gestionar(request) -> bool:
    return bool(request.roles & GESTIONAN)


def _sin_permiso() -> JsonResponse:
    return _error(403, 'SIN_PERMISO', 'La junta directiva solo consulta los casos de fraude.')


def _uuid(valor) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(valor)) if valor else None
    except ValueError:
        return None


def _resumen_estados() -> dict:
    conteo = dict(CasoFraude.objects.values_list('estado').annotate(n=Count('id')))
    return {estado: conteo.get(estado, 0) for estado in CasoFraude.Estado.values}


def _listar(request):
    consulta = (CasoFraude.objects.select_related('restriccion').annotate(total_anomalias=Count('anomalias'))
                .order_by('-actualizado_en', '-numero'))
    errores = {}
    estado = request.GET.get('estado', '').strip().upper()
    if estado:
        if estado not in CasoFraude.Estado.values:
            errores['estado'] = f'uno de {", ".join(CasoFraude.Estado.values)}'
        consulta = consulta.filter(estado=estado)
    usuario = request.GET.get('usuario', '').strip()
    if usuario:
        usuario_id = _uuid(usuario)
        if usuario_id is None:
            errores['usuario'] = 'UUID del usuario'
        consulta = consulta.filter(usuario_id=usuario_id)
    # Filtro por cédula (S7-06): coincide por el usuario, no por la columna congelada
    # numero_documento (que está vacía en los casos abiertos antes de resolver contra ms01).
    # Se resuelve la cédula a usuarios (ms01) y se incluye también el usuario del propio caso
    # cuya columna ya coincide, por si algún usuario ya no está en la cadena de auditoría.
    cedula = request.GET.get('cedula', '').strip()
    if cedula:
        ids = set(casos.usuarios_con_cedula(cedula))
        ids.update(CasoFraude.objects.filter(numero_documento=cedula).values_list('usuario_id', flat=True))
        consulta = consulta.filter(usuario_id__in=ids)
    if request.GET.get('fraudulentos', '').lower() == 'true':
        consulta = consulta.filter(estado=CasoFraude.Estado.CONFIRMADO)
    try:
        limite = _entero(request.GET.get('limite'), LIMITE_DEFECTO, 1, LIMITE_MAXIMO)
        numero = _entero(request.GET.get('pagina'), 1, 1)
    except ValueError:
        errores['pagina'] = f'limite de 1 a {LIMITE_MAXIMO} y pagina ≥ 1'
    if errores:
        return _error(400, 'PARAMETRO_INVALIDO', 'Revise los filtros.', campos=errores)
    paginador = Paginator(consulta, limite)
    try:
        pagina = paginador.page(numero)
    except EmptyPage:
        pagina = None
    cedulas = casos.ResolutorCedulas()
    return JsonResponse({
        'casos': [caso_json(c, cedulas=cedulas) for c in pagina] if pagina else [],
        'total': paginador.count,
        'pagina': numero,
        'paginas': paginador.num_pages if paginador.count else 0,
        'porEstado': _resumen_estados(),
        'puedeGestionar': _puede_gestionar(request),
    })


def _anomalias(ids, usuario_id) -> tuple[list[Anomalia], str | None]:
    if ids is None:
        return [], None
    if not isinstance(ids, list) or not all(_uuid(i) for i in ids):
        return [], 'lista de UUID de anomalías'
    encontradas = list(Anomalia.objects.filter(id__in=[_uuid(i) for i in ids], usuario_id=usuario_id))
    if len(encontradas) != len(set(ids)):
        return [], 'alguna anomalía no existe o es de otro usuario'
    return encontradas, None


def _abrir(request):
    if not _puede_gestionar(request):
        return _sin_permiso()
    datos = _cuerpo(request)
    if datos is None:
        return _error(400, 'CUERPO_INVALIDO', 'El cuerpo debe ser un objeto JSON.')
    usuario_id = _uuid(datos.get('usuarioId'))
    if usuario_id is None:
        return _error(400, 'DATOS_INVALIDOS', 'Revise los campos.', campos={'usuarioId': 'UUID del usuario'})
    anomalias, error = _anomalias(datos.get('anomalias'), usuario_id)
    if error:
        return _error(400, 'DATOS_INVALIDOS', 'Revise los campos.', campos={'anomalias': error})
    try:
        nuevo = casos.abrir(usuario_id, datos.get('resumen'), request.actor_id, request.roles, anomalias)
    except casos.DatosInvalidos as exc:
        return _error(400, 'DATOS_INVALIDOS', 'Revise los campos.', campos=exc.campos)
    except casos.CasoActivoExiste as exc:
        return _error(409, 'CASO_ACTIVO_EXISTE', 'El usuario ya tiene un caso activo.', casoId=str(exc.caso.id))
    return JsonResponse(caso_json(nuevo, detalle=True), status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
@con_roles(OFICIAL, ADMINISTRADOR, JUNTA)
def lista_casos(request):
    return _listar(request) if request.method == 'GET' else _abrir(request)


def _caso(caso_id) -> CasoFraude | None:
    return CasoFraude.objects.select_related('restriccion').filter(id=caso_id).first()


@require_GET
@con_roles(OFICIAL, ADMINISTRADOR, JUNTA)
def caso(request, caso_id):
    encontrado = _caso(caso_id)
    if encontrado is None:
        return _error(404, 'CASO_NO_EXISTE', 'No existe ese caso de fraude.')
    return JsonResponse({**caso_json(encontrado, detalle=True), 'puedeGestionar': _puede_gestionar(request)})


def _ejecutar(request, encontrado: CasoFraude, datos: dict):
    tipo = datos.get('tipo')
    if tipo == 'NOTA':
        casos.anotar(encontrado, datos.get('nota'), request.actor_id, request.roles)
        return None
    if tipo == 'CAMBIO_ESTADO':
        casos.cambiar_estado(encontrado, datos.get('estado'), datos.get('nota'), request.actor_id, request.roles)
        return None
    anomalias, error = _anomalias([datos.get('anomaliaId')], encontrado.usuario_id)
    if error:
        return _error(400, 'DATOS_INVALIDOS', 'Revise los campos.', campos={'anomaliaId': error})
    if not casos.vincular(encontrado, anomalias[0], request.actor_id, request.roles):
        return _error(409, 'YA_VINCULADA', 'La anomalía ya está en el caso.')
    return None


@csrf_exempt
@require_POST
@con_roles(OFICIAL, ADMINISTRADOR, JUNTA)
def acciones(request, caso_id):
    if not _puede_gestionar(request):
        return _sin_permiso()
    encontrado = _caso(caso_id)
    if encontrado is None:
        return _error(404, 'CASO_NO_EXISTE', 'No existe ese caso de fraude.')
    datos = _cuerpo(request)
    if datos is None:
        return _error(400, 'CUERPO_INVALIDO', 'El cuerpo debe ser un objeto JSON.')
    if datos.get('tipo') not in ACCIONES:
        return _error(400, 'DATOS_INVALIDOS', 'Revise los campos.', campos={'tipo': f'uno de {", ".join(ACCIONES)}'})
    try:
        respuesta = _ejecutar(request, encontrado, datos)
    except casos.DatosInvalidos as exc:
        return _error(400, 'DATOS_INVALIDOS', 'Revise los campos.', campos=exc.campos)
    except casos.TransicionInvalida as exc:
        return _error(409, 'TRANSICION_INVALIDA', str(exc))
    except casos.CasoActivoExiste as exc:
        return _error(409, 'CASO_ACTIVO_EXISTE', 'El usuario ya tiene otro caso activo.', casoId=str(exc.caso.id))
    if respuesta is not None:
        return respuesta
    return JsonResponse({**caso_json(_caso(caso_id), detalle=True), 'puedeGestionar': True}, status=201)


@require_GET
@con_roles(OFICIAL, ADMINISTRADOR, JUNTA)
def fraude_usuario(request, usuario_id):
    confirmado = casos.fraudulento(usuario_id)
    abierto = casos.activo(usuario_id)
    return JsonResponse({
        'usuarioId': str(usuario_id),
        'fraudulento': confirmado is not None,
        'casoConfirmado': caso_json(confirmado) if confirmado else None,
        'casoActivo': caso_json(abierto) if abierto else None,
        'anomalias': Anomalia.objects.filter(usuario_id=usuario_id).count(),
    })

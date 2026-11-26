"""API de anomalías y reglas (S6-07, AUD-173).

inf01 publica ``/api/cumplimiento/*`` → ``/cumplimiento/*`` y
``/api/admin/reglas-anomalia`` → ``/admin/reglas-anomalia`` con ``X-Usuario-Id`` y
``X-Usuario-Roles``.

- ``GET   /cumplimiento/alertas?estado&usuario&regla&limite&pagina``: anomalías, la más
  reciente primero (oficial de cumplimiento o administrador).
- ``GET   /cumplimiento/alertas/{id}``: una anomalía con su explicación y restricción.
- ``PATCH /cumplimiento/alertas/{id}`` ``{estado, notas}``: la investigación (solo el
  oficial de cumplimiento): ``EN_INVESTIGACION``, ``DESCARTADA`` o ``CONFIRMADA``.
- ``GET   /admin/reglas-anomalia``: reglas con su configuración y sus límites.
- ``PUT   /admin/reglas-anomalia/{codigo}`` ``{activa?, parametros?}``: solo el administrador.
"""

import json
import uuid
from functools import wraps

from django.core.paginator import EmptyPage, Paginator
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from . import casos
from .deteccion import configuracion
from .models import Anomalia, ReglaAnomalia
from .reglas import REGLAS, ParametrosInvalidos
from .sobre import iso
from .views import a_json as restriccion_json

OFICIAL = 'OFICIAL_CUMPLIMIENTO'
ADMINISTRADOR = 'ADMINISTRADOR'
LIMITE_DEFECTO, LIMITE_MAXIMO = 50, 200
NOTAS_MAXIMO = 2000
ESTADOS_REVISION = (Anomalia.Estado.EN_INVESTIGACION, Anomalia.Estado.DESCARTADA, Anomalia.Estado.CONFIRMADA)


def _error(estado: int, codigo: str, mensaje: str, **extra) -> JsonResponse:
    return JsonResponse({'error': codigo, 'mensaje': mensaje, **extra}, status=estado)


def con_roles(*permitidos: str):
    def decorador(vista):
        @wraps(vista)
        def envuelta(request, *args, **kwargs):
            try:
                actor = uuid.UUID(request.headers.get('X-Usuario-Id', ''))
            except ValueError:
                return _error(401, 'NO_AUTENTICADO', 'Falta la sesión.')
            roles = {rol.strip() for rol in request.headers.get('X-Usuario-Roles', '').split(',')}
            if not roles & set(permitidos):
                return _error(403, 'SIN_PERMISO', 'Su rol no puede consultar ni cambiar esto.')
            request.actor_id, request.roles = actor, roles
            return vista(request, *args, **kwargs)
        return envuelta
    return decorador


def _cuerpo(request) -> dict | None:
    try:
        datos = json.loads(request.body or b'{}')
    except (ValueError, UnicodeDecodeError):
        return None
    return datos if isinstance(datos, dict) else None


def anomalia_json(a: Anomalia, cedulas: 'casos.ResolutorCedulas | None' = None) -> dict:
    regla = REGLAS.get(a.regla)
    # Único dato personal del usuario que se expone (S7-06); se resuelve de la cadena de
    # auditoría igual que en los casos de fraude. Opcional: si no hay o db06 no responde, None.
    numero_documento = cedulas.cedula(a.usuario_id) if cedulas is not None else ''
    return {
        'id': str(a.id),
        'usuarioId': str(a.usuario_id),
        'numeroDocumento': numero_documento or None,
        'regla': a.regla,
        'nombreRegla': regla.nombre if regla else a.regla,
        'detectadaEn': iso(a.detectada_en),
        'ventanaDesde': iso(a.ventana_desde),
        'ventanaHasta': iso(a.ventana_hasta),
        'explicacion': a.explicacion,
        'metricas': a.metricas,
        'parametros': a.parametros,
        'eventoOrigen': str(a.evento_origen),
        'eventoAnomalia': str(a.evento_anomalia),
        'estado': a.estado,
        'notas': a.notas or None,
        'revisadaPor': str(a.revisada_por) if a.revisada_por else None,
        'revisadaEn': iso(a.revisada_en) if a.revisada_en else None,
        'restriccion': restriccion_json(a.restriccion) if a.restriccion else None,
    }


def _entero(valor, defecto: int, minimo: int, maximo: int | None = None) -> int:
    if valor in (None, ''):
        return defecto
    numero = int(valor)
    if numero < minimo or (maximo is not None and numero > maximo):
        raise ValueError(valor)
    return numero


@require_GET
@con_roles(OFICIAL, ADMINISTRADOR)
def alertas(request):
    consulta = Anomalia.objects.select_related('restriccion').order_by('-detectada_en', '-id')
    errores = {}
    estado = request.GET.get('estado', '').strip().upper()
    if estado:
        if estado not in Anomalia.Estado.values:
            errores['estado'] = f'uno de {", ".join(Anomalia.Estado.values)}'
        consulta = consulta.filter(estado=estado)
    usuario = request.GET.get('usuario', '').strip()
    if usuario:
        try:
            consulta = consulta.filter(usuario_id=uuid.UUID(usuario))
        except ValueError:
            errores['usuario'] = 'UUID del usuario'
    # Filtro por cédula (S7-06): Anomalia solo guarda usuario_id, así que se traduce la
    # cédula a los usuarios que la tienen en la cadena de auditoría y se filtra por ellos.
    cedula = request.GET.get('cedula', '').strip()
    if cedula:
        consulta = consulta.filter(usuario_id__in=casos.usuarios_con_cedula(cedula))
    regla = request.GET.get('regla', '').strip().upper()
    if regla:
        if regla not in REGLAS:
            errores['regla'] = f'uno de {", ".join(sorted(REGLAS))}'
        consulta = consulta.filter(regla=regla)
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
        'alertas': [anomalia_json(a, cedulas) for a in pagina] if pagina else [],
        'total': paginador.count,
        'pagina': numero,
        'paginas': paginador.num_pages if paginador.count else 0,
        'nuevas': Anomalia.objects.filter(estado=Anomalia.Estado.NUEVA).count(),
    })


@csrf_exempt
@require_http_methods(['GET', 'PATCH'])
@con_roles(OFICIAL, ADMINISTRADOR)
def alerta(request, anomalia_id):
    anomalia = Anomalia.objects.select_related('restriccion').filter(id=anomalia_id).first()
    if anomalia is None:
        return _error(404, 'ANOMALIA_NO_EXISTE', 'No existe esa anomalía.')
    if request.method == 'GET':
        return JsonResponse(anomalia_json(anomalia, casos.ResolutorCedulas()))
    if OFICIAL not in request.roles:
        return _error(403, 'SIN_PERMISO', 'Solo el oficial de cumplimiento investiga las anomalías.')
    datos = _cuerpo(request)
    if datos is None:
        return _error(400, 'CUERPO_INVALIDO', 'El cuerpo debe ser un objeto JSON.')
    errores = {}
    estado = datos.get('estado')
    if estado is not None and estado not in ESTADOS_REVISION:
        errores['estado'] = f'uno de {", ".join(ESTADOS_REVISION)}'
    notas = datos.get('notas')
    if notas is not None and (not isinstance(notas, str) or len(notas) > NOTAS_MAXIMO):
        errores['notas'] = f'texto de hasta {NOTAS_MAXIMO} caracteres'
    if estado is None and notas is None:
        errores['estado'] = 'envíe estado, notas o ambos'
    if errores:
        return _error(400, 'DATOS_INVALIDOS', 'Revise los campos.', campos=errores)
    if estado is not None:
        anomalia.estado = estado
    if notas is not None:
        anomalia.notas = notas.strip()
    anomalia.revisada_por, anomalia.revisada_en = request.actor_id, timezone.now()
    anomalia.save(update_fields=['estado', 'notas', 'revisada_por', 'revisada_en'])
    return JsonResponse(anomalia_json(anomalia, casos.ResolutorCedulas()))


def regla_json(codigo: str) -> dict:
    config = configuracion(codigo)
    fila = ReglaAnomalia.objects.filter(codigo=codigo).first()
    regla = config.regla
    return {
        'codigo': codigo,
        'nombre': regla.nombre,
        'descripcion': regla.descripcion,
        'eventos': list(regla.tipos),
        'activa': config.activa,
        'parametros': config.parametros,
        'esquema': {nombre: p.a_json() for nombre, p in regla.esquema().items()},
        'actualizadaEn': iso(fila.actualizada_en) if fila else None,
        'actualizadaPor': str(fila.actualizada_por) if fila and fila.actualizada_por else None,
    }


@require_GET
@con_roles(ADMINISTRADOR, OFICIAL)
def lista_reglas(request):
    return JsonResponse({'reglas': [regla_json(codigo) for codigo in sorted(REGLAS)]})


@csrf_exempt
@require_http_methods(['GET', 'PUT'])
@con_roles(ADMINISTRADOR, OFICIAL)
def detalle_regla(request, codigo):
    codigo = codigo.upper()
    if codigo not in REGLAS:
        return _error(404, 'REGLA_NO_EXISTE', 'No existe esa regla.')
    if request.method == 'GET':
        return JsonResponse(regla_json(codigo))
    if ADMINISTRADOR not in request.roles:
        return _error(403, 'SIN_PERMISO', 'Solo el administrador configura las reglas.')
    datos = _cuerpo(request)
    if datos is None:
        return _error(400, 'CUERPO_INVALIDO', 'El cuerpo debe ser un objeto JSON.')
    actual = configuracion(codigo)
    errores = {}
    activa = datos.get('activa', actual.activa)
    if not isinstance(activa, bool):
        errores['activa'] = 'true o false'
    try:
        parametros = actual.regla.validar(datos.get('parametros', {}), base=actual.parametros)
    except ParametrosInvalidos as exc:
        errores.update(exc.campos)
    if errores:
        return _error(400, 'DATOS_INVALIDOS', 'Revise los campos.', campos=errores)
    ReglaAnomalia.objects.update_or_create(codigo=codigo, defaults={
        'activa': activa, 'parametros': parametros, 'actualizada_por': request.actor_id})
    return JsonResponse(regla_json(codigo))

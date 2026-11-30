"""Actividad del usuario investigado y reportes de auditoría (27-nov).

inf01 publica ``/api/auditoria/*`` → ``/auditoria/*`` con ``X-Usuario-Id`` y
``X-Usuario-Roles``. Consultan y generan el oficial de cumplimiento y el administrador.

- ``GET  /auditoria/usuarios/{id}/actividad?dias=30``: métricas del usuario frente al
  promedio de la plataforma, serie diaria, órdenes con su último estado, anomalías,
  restricción vigente y caso de fraude (UI-OFC-03, HU-51, HU-53).
- ``GET  /auditoria/reportes?limite&pagina``: historial (quién generó cada reporte y cuándo).
- ``POST /auditoria/reportes`` ``{desde?, hasta?, usuarioId?, cedula?}``: genera y guarda un
  reporte (UI-OFC-05, HU-52, RF-58, CU-35). Con ``cedula`` el reporte es del usuario que la
  tiene; si no hay ninguno, si no coincide con ``usuarioId`` o si hay varios: 400 en
  ``campos.cedula``.
- ``GET  /auditoria/reportes/{id}?formato=json|csv|pdf``: el reporte o su descarga.
"""

import re
import uuid

from django.core.paginator import EmptyPage, Paginator
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from auditoria.views import almacen

from . import actividad, casos, reportes
from .models import CasoFraude, ReporteAuditoria
from .vistas_anomalias import ADMINISTRADOR, OFICIAL, _cuerpo, _error, con_roles

LIMITE_DEFECTO, LIMITE_MAXIMO = 20, 100
CEDULA = re.compile(r'[0-9A-Za-z-]{4,20}')
FORMATOS = {
    'csv': ('text/csv; charset=utf-8', 'csv', reportes.a_csv),
    'pdf': ('application/pdf', 'pdf', reportes.a_pdf),
}


def _entero(valor, defecto: int, minimo: int, maximo: int) -> int:
    if valor in (None, ''):
        return defecto
    numero = int(valor)
    if not minimo <= numero <= maximo:
        raise ValueError(valor)
    return numero


@require_GET
@con_roles(OFICIAL, ADMINISTRADOR)
def actividad_usuario(request, usuario_id):
    try:
        dias = _entero(request.GET.get('dias'), actividad.DIAS_DEFECTO, 1, actividad.DIAS_MAXIMO)
    except ValueError:
        return _error(400, 'PARAMETRO_INVALIDO', f'dias va de 1 a {actividad.DIAS_MAXIMO}.')
    periodo = actividad.ultimos_dias(dias, timezone.now())
    datos = actividad.de_usuario(usuario_id, periodo, almacen())
    datos['numeroDocumento'] = casos.cedula_de(usuario_id) or None
    return JsonResponse(datos)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
@con_roles(OFICIAL, ADMINISTRADOR)
def lista_reportes(request):
    if request.method == 'POST':
        return _generar(request)
    try:
        limite = _entero(request.GET.get('limite'), LIMITE_DEFECTO, 1, LIMITE_MAXIMO)
        numero = _entero(request.GET.get('pagina'), 1, 1, 1_000_000)
    except ValueError:
        return _error(400, 'PARAMETRO_INVALIDO', f'limite va de 1 a {LIMITE_MAXIMO} y pagina desde 1.')
    paginas = Paginator(ReporteAuditoria.objects.all(), limite)
    try:
        pagina = paginas.page(numero)
        filas = [reportes.resumen_json(r) for r in pagina.object_list]
    except EmptyPage:
        filas = []
    return JsonResponse({'reportes': filas, 'total': paginas.count, 'pagina': numero, 'limite': limite})


def _usuarios_de_cedula(cedula: str) -> list[uuid.UUID]:
    """Usuarios con esa cédula: los de la cadena de auditoría resueltos en ms01 y, como en
    el filtro de casos, los de un caso de fraude que la tenga guardada. Sin repetir."""
    encontrados = list(casos.usuarios_con_cedula(cedula))
    encontrados += CasoFraude.objects.filter(numero_documento=cedula).values_list('usuario_id', flat=True)
    return list(dict.fromkeys(encontrados))


def _error_cedula(motivo: str) -> JsonResponse:
    return _error(400, 'DATOS_INVALIDOS', 'Revise los datos del reporte.', campos={'cedula': motivo})


def _generar(request):
    cuerpo = _cuerpo(request)
    if cuerpo is None:
        return _error(400, 'CUERPO_INVALIDO', 'Envíe un objeto JSON.')
    ahora = timezone.now()
    try:
        periodo, usuario = reportes.leer_parametros(cuerpo, ahora.date())
    except reportes.DatosInvalidos as exc:
        return _error(400, 'DATOS_INVALIDOS', 'Revise los datos del reporte.', campos=exc.campos)
    # Con cédula, el reporte es del usuario que la tiene (ms01 no busca por documento).
    cedula = str(cuerpo.get('cedula') or '').strip()
    if cedula:
        if not CEDULA.fullmatch(cedula):
            return _error_cedula('de 4 a 20 letras o números')
        candidatos = _usuarios_de_cedula(cedula)
        if not candidatos:
            return _error_cedula('no hay un usuario con esa cédula')
        if usuario and usuario not in candidatos:
            return _error_cedula('no corresponde al usuario indicado')
        if not usuario and len(candidatos) > 1:
            return _error_cedula('varios usuarios tienen esa cédula; indique el usuario')
        usuario = usuario or candidatos[0]
    elif usuario:
        cedula = casos.cedula_de(usuario)
    nuevo = reportes.generar(periodo, usuario, request.actor_id, request.roles, ahora, cedula)
    return JsonResponse(reportes.detalle_json(nuevo), status=201)


@require_GET
@con_roles(OFICIAL, ADMINISTRADOR)
def reporte(request, reporte_id: uuid.UUID):
    encontrado = ReporteAuditoria.objects.filter(id=reporte_id).first()
    if encontrado is None:
        return _error(404, 'NO_ENCONTRADO', 'No existe ese reporte.')
    formato = (request.GET.get('formato') or 'json').lower()
    if formato == 'json':
        return JsonResponse(reportes.detalle_json(encontrado))
    if formato not in FORMATOS:
        return _error(400, 'PARAMETRO_INVALIDO', 'formato es json, csv o pdf.')
    tipo, extension, convertir = FORMATOS[formato]
    respuesta = HttpResponse(convertir(encontrado), content_type=tipo)
    respuesta['Content-Disposition'] = (
        f'attachment; filename="reporte-auditoria-{encontrado.numero}.{extension}"')
    respuesta['X-Huella-Reporte'] = encontrado.huella
    return respuesta

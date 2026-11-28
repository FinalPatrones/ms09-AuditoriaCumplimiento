"""Reportes de auditoría (27-nov, UI-OFC-05, HU-52, RF-58, CU-35).

Un reporte cubre un periodo (y, si se pide, un solo usuario) y reúne:

- **Resumen de actividad**: órdenes, ejecuciones, montos, cancelaciones, depósitos y
  retiros (``actividad_operacion``), con los usuarios activos.
- **Comparación con el promedio**: con usuario, sus métricas frente al promedio por
  usuario activo; sin usuario, los usuarios con más monto ejecutado y cuántas veces el
  promedio representan.
- **Operaciones anómalas**: anomalías detectadas en el periodo por regla y estado, con
  su explicación; casos de fraude abiertos y restricciones impuestas.

Se calcula una vez y se guarda (``ReporteAuditoria``) con quién lo generó, cuándo y la
huella SHA-256 del contenido. Se descarga en JSON, CSV (para Excel) o PDF.
"""

import csv
import hashlib
import io
import json
import uuid
from datetime import date, datetime, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Count, Max, Sum
from django.db.models import Q as Filtro

from . import actividad, pdf
from .models import ActividadOperacion, Anomalia, CasoFraude, ReporteAuditoria, Restriccion
from .reglas import EJECUCIONES, ORDEN_CREADA, REGLAS
from .sobre import iso

DIAS_MAXIMO = 366
DESTACADOS = 10
MAXIMO_ANOMALIAS = 200
REINTENTOS_NUMERO = 3
ETIQUETAS = {
    'ordenes': 'Órdenes creadas', 'ejecuciones': 'Ejecuciones', 'montoEjecutado': 'Monto ejecutado (USD)',
    'cancelaciones': 'Cancelaciones del usuario', 'depositos': 'Depósitos', 'montoDepositado': 'Monto depositado (USD)',
    'retiros': 'Retiros', 'montoRetirado': 'Monto retirado (USD)', 'tickers': 'Activos distintos',
    'diasActivos': 'Días con actividad',
}


class DatosInvalidos(ValueError):
    def __init__(self, campos: dict[str, str]):
        super().__init__(', '.join(f'{k}: {v}' for k, v in campos.items()))
        self.campos = campos


def _fecha(valor, campo: str, errores: dict) -> date | None:
    if valor in (None, ''):
        return None
    try:
        return date.fromisoformat(str(valor))
    except ValueError:
        errores[campo] = 'fecha AAAA-MM-DD'
        return None


def leer_parametros(cuerpo: dict, hoy: date) -> tuple[actividad.Periodo, uuid.UUID | None]:
    """Valida ``{desde?, hasta?, usuarioId?}``. Sin fechas, los últimos 30 días."""
    errores: dict[str, str] = {}
    hasta = _fecha(cuerpo.get('hasta'), 'hasta', errores) or hoy
    desde = _fecha(cuerpo.get('desde'), 'desde', errores) or hasta - timedelta(days=actividad.DIAS_DEFECTO - 1)
    usuario = None
    if cuerpo.get('usuarioId'):
        try:
            usuario = uuid.UUID(str(cuerpo['usuarioId']))
        except ValueError:
            errores['usuarioId'] = 'UUID del usuario'
    if not errores:
        if desde > hasta:
            errores['desde'] = 'no puede ser posterior a hasta'
        elif hasta > hoy:
            errores['hasta'] = 'no puede estar en el futuro'
        elif (hasta - desde).days + 1 > DIAS_MAXIMO:
            errores['desde'] = f'el periodo va hasta {DIAS_MAXIMO} días'
    if errores:
        raise DatosInvalidos(errores)
    return actividad.entre_fechas(desde, hasta), usuario


def _destacados(periodo: actividad.Periodo, prom: dict) -> list[dict]:
    filas = (ActividadOperacion.objects.filter(ocurrido_en__gte=periodo.desde, ocurrido_en__lt=periodo.hasta)
             .values('usuario_id')
             .annotate(ordenes=Count('event_id', filter=Filtro(tipo=ORDEN_CREADA)),
                       ejecuciones=Count('event_id', filter=Filtro(tipo__in=EJECUCIONES)),
                       monto=Sum('monto', filter=Filtro(tipo__in=EJECUCIONES)))
             .filter(monto__isnull=False).order_by('-monto', 'usuario_id')[:DESTACADOS])
    base = float(prom['montoEjecutado'])
    return [{
        'usuarioId': str(f['usuario_id']),
        'ordenes': f['ordenes'],
        'ejecuciones': f['ejecuciones'],
        'montoEjecutado': actividad._decimal(f['monto']),  # pylint: disable=protected-access
        'vecesElPromedio': round(float(f['monto']) / base, 2) if base else None,
    } for f in filas]


def _anomalias(periodo: actividad.Periodo, usuario: uuid.UUID | None) -> dict:
    consulta = Anomalia.objects.filter(detectada_en__gte=periodo.desde, detectada_en__lt=periodo.hasta)
    if usuario:
        consulta = consulta.filter(usuario_id=usuario)
    por_estado = {f['estado']: f['n'] for f in consulta.values('estado').annotate(n=Count('id'))}
    por_regla = [{'regla': f['regla'], 'nombre': REGLAS[f['regla']].nombre if f['regla'] in REGLAS else f['regla'],
                  'total': f['n'], 'confirmadas': f['confirmadas']}
                 for f in consulta.values('regla').annotate(
                     n=Count('id'), confirmadas=Count('id', filter=Filtro(estado=Anomalia.Estado.CONFIRMADA)))
                 .order_by('-n', 'regla')]
    detalle = [{
        'id': str(a.id), 'usuarioId': str(a.usuario_id), 'regla': a.regla, 'estado': a.estado,
        'detectadaEn': iso(a.detectada_en), 'explicacion': a.explicacion,
    } for a in consulta.order_by('-detectada_en')[:MAXIMO_ANOMALIAS]]
    return {'total': sum(por_estado.values()), 'porEstado': por_estado, 'porRegla': por_regla, 'detalle': detalle}


def _conteo(consulta, campo: str) -> dict:
    return {f[campo]: f['n'] for f in consulta.values(campo).annotate(n=Count('id'))}


def contenido(periodo: actividad.Periodo, usuario: uuid.UUID | None, cedula: str = '') -> dict:
    """Arma el reporte (sin guardarlo)."""
    totales, activos = actividad.plataforma(periodo)
    prom = actividad.promedio(totales, activos)
    del_periodo = ActividadOperacion.objects.filter(ocurrido_en__gte=periodo.desde, ocurrido_en__lt=periodo.hasta)
    if usuario:
        suyas = actividad.metricas(del_periodo.filter(usuario_id=usuario))
        resumen = suyas
        comparacion = {'usuario': suyas, 'promedio': prom, 'factores': actividad.factores(suyas, prom),
                       'destacados': []}
    else:
        resumen = totales
        comparacion = {'usuario': None, 'promedio': prom, 'factores': None, 'destacados': _destacados(periodo, prom)}
    casos = CasoFraude.objects.filter(abierto_en__gte=periodo.desde, abierto_en__lt=periodo.hasta)
    restricciones = Restriccion.objects.filter(restringida_en__gte=periodo.desde, restringida_en__lt=periodo.hasta)
    if usuario:
        casos, restricciones = casos.filter(usuario_id=usuario), restricciones.filter(usuario_id=usuario)
    return {
        'periodo': periodo.a_json(),
        'usuario': {'usuarioId': str(usuario), 'numeroDocumento': cedula or None} if usuario else None,
        'resumen': {**resumen, 'usuariosActivos': activos},
        'comparacion': comparacion,
        'anomalias': _anomalias(periodo, usuario),
        'casosFraude': {'total': casos.count(), 'porEstado': _conteo(casos, 'estado')},
        'restricciones': {'total': restricciones.count(), 'porOrigen': _conteo(restricciones, 'origen')},
    }


def huella(datos: dict) -> str:
    return hashlib.sha256(json.dumps(datos, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def generar(periodo: actividad.Periodo, usuario: uuid.UUID | None, actor: uuid.UUID, roles: set[str],
            ahora: datetime, cedula: str = '') -> ReporteAuditoria:
    datos = contenido(periodo, usuario, cedula)
    for intento in range(REINTENTOS_NUMERO):
        try:
            with transaction.atomic():
                numero = (ReporteAuditoria.objects.aggregate(m=Max('numero'))['m'] or 0) + 1
                return ReporteAuditoria.objects.create(
                    numero=numero, generado_por=actor, generado_roles=','.join(sorted(roles))[:120],
                    generado_en=ahora, desde=periodo.desde, hasta=periodo.hasta, usuario_id=usuario,
                    contenido=datos, huella=huella(datos))
        except IntegrityError:
            # Dos reportes a la vez tomaron el mismo número: se reintenta con el siguiente.
            if intento == REINTENTOS_NUMERO - 1:
                raise
    raise AssertionError('inalcanzable')


def resumen_json(r: ReporteAuditoria) -> dict:
    """Fila del historial: quién, cuándo, qué periodo y las cifras principales."""
    datos = r.contenido
    return {
        'id': str(r.id),
        'numero': r.numero,
        'generadoPor': str(r.generado_por),
        'generadoRoles': [x for x in r.generado_roles.split(',') if x],
        'generadoEn': iso(r.generado_en),
        'periodo': datos['periodo'],
        'usuario': datos['usuario'],
        'ordenes': datos['resumen']['ordenes'],
        'montoEjecutado': datos['resumen']['montoEjecutado'],
        'anomalias': datos['anomalias']['total'],
        'huella': r.huella,
    }


def detalle_json(r: ReporteAuditoria) -> dict:
    return {**resumen_json(r), 'contenido': r.contenido}


def _filas(r: ReporteAuditoria) -> list[list[str]]:
    """El reporte como tabla (secciones separadas por una fila vacía): base del CSV y del PDF."""
    d = r.contenido
    usuario = d['usuario']
    filas = [
        [f'Reporte de auditoría N.º {r.numero}'],
        ['Generado', iso(r.generado_en), 'por', str(r.generado_por)],
        ['Periodo', d['periodo']['desde'][:10], 'a', _dia_anterior(d['periodo']['hasta'])],
        ['Alcance', f"Usuario {usuario['usuarioId']}" + (f" (cédula {usuario['numeroDocumento']})"
                                                           if usuario['numeroDocumento'] else '')
         if usuario else 'Toda la plataforma'],
        ['Huella SHA-256', r.huella],
        [],
        ['Resumen de actividad'],
        ['Usuarios activos', str(d['resumen']['usuariosActivos'])],
    ]
    filas += [[ETIQUETAS[k], str(d['resumen'][k])] for k in actividad.METRICAS]
    comparacion = d['comparacion']
    filas += [[], ['Comparación con el promedio por usuario activo']]
    if comparacion['usuario']:
        filas.append(['Métrica', 'Usuario', 'Promedio', 'Veces el promedio'])
        filas += [[ETIQUETAS[k], str(comparacion['usuario'][k]), comparacion['promedio'][k],
                   '' if comparacion['factores'][k] is None else str(comparacion['factores'][k])]
                  for k in actividad.METRICAS]
    else:
        filas.append(['Promedio de monto ejecutado (USD)', comparacion['promedio']['montoEjecutado']])
        filas.append(['Usuario', 'Órdenes', 'Ejecuciones', 'Monto ejecutado (USD)', 'Veces el promedio'])
        filas += [[x['usuarioId'], str(x['ordenes']), str(x['ejecuciones']), x['montoEjecutado'],
                   '' if x['vecesElPromedio'] is None else str(x['vecesElPromedio'])]
                  for x in comparacion['destacados']]
    anomalias = d['anomalias']
    filas += [[], ['Operaciones anómalas', str(anomalias['total'])]]
    filas += [['Estado', estado, str(n)] for estado, n in sorted(anomalias['porEstado'].items())]
    filas += [['Regla', x['nombre'], str(x['total']), f"{x['confirmadas']} confirmadas"] for x in anomalias['porRegla']]
    if anomalias['detalle']:
        filas.append(['Detectada', 'Usuario', 'Regla', 'Estado', 'Explicación'])
        filas += [[a['detectadaEn'], a['usuarioId'], a['regla'], a['estado'], a['explicacion']]
                  for a in anomalias['detalle']]
    filas += [[], ['Casos de fraude abiertos', str(d['casosFraude']['total'])]]
    filas += [['Estado', e, str(n)] for e, n in sorted(d['casosFraude']['porEstado'].items())]
    filas += [['Restricciones impuestas', str(d['restricciones']['total'])]]
    filas += [['Origen', o, str(n)] for o, n in sorted(d['restricciones']['porOrigen'].items())]
    return filas


def _dia_anterior(instante: str) -> str:
    return (date.fromisoformat(instante[:10]) - timedelta(days=1)).isoformat()


def a_csv(r: ReporteAuditoria) -> bytes:
    """CSV para Excel: UTF-8 con BOM y punto y coma (como las exportaciones de ms10)."""
    salida = io.StringIO()
    escritor = csv.writer(salida, delimiter=';', lineterminator='\r\n')
    escritor.writerows(_filas(r))
    return ('﻿' + salida.getvalue()).encode('utf-8')


def a_pdf(r: ReporteAuditoria) -> bytes:
    lineas = []
    for fila in _filas(r):
        if len(fila) == 1 or (len(fila) == 2 and fila[0] in ('Operaciones anómalas', 'Casos de fraude abiertos')):
            lineas.append(pdf.Linea(' '.join(fila), titulo=True))
        else:
            lineas.append(pdf.Linea(' · '.join(c for c in fila if c != '')))
    return pdf.documento(lineas, f'Reporte de auditoría {r.numero}', f'Acciones UD · Reporte N.º {r.numero}')

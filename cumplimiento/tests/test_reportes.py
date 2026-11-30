"""Actividad del usuario investigado y reportes de auditoría (27-nov, UI-OFC-03 y UI-OFC-05)."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest import mock

from django.db import IntegrityError
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from elasticsearch import TransportError

from cumplimiento import actividad, pdf, reportes
from cumplimiento.models import ActividadOperacion, Anomalia, CasoFraude, ReporteAuditoria, Restriccion

from .test_casos import OFICIAL
from .test_deteccion import OTRO, USUARIO

TERCERO = '66666666-6666-4666-8666-666666666666'
ADMIN = '44444444-4444-4444-8444-444444444444'
ORDEN_ABIERTA = 'aaaaaaaa-0000-4000-8000-000000000001'
ORDEN_CERRADA = 'aaaaaaaa-0000-4000-8000-000000000002'


def h(roles='OFICIAL_CUMPLIMIENTO', usuario=str(OFICIAL)):
    return {'HTTP_X_USUARIO_ID': usuario, 'HTTP_X_USUARIO_ROLES': roles}


def operacion(usuario, tipo, monto=None, ticker='AAPL', hace_dias=0, orden=None):
    return ActividadOperacion.objects.create(
        event_id=uuid.uuid4(), usuario_id=usuario, orden_id=orden, tipo=tipo, ticker=ticker,
        monto=None if monto is None else Decimal(monto), ocurrido_en=timezone.now() - timedelta(days=hace_dias))


def sembrar():
    """USUARIO opera mucho más que OTRO y TERCERO, con una anomalía y una restricción."""
    for dia in range(3):
        operacion(USUARIO, 'OrdenCreada', '10000', hace_dias=dia)
        operacion(USUARIO, 'OrdenEjecutada', '10000', hace_dias=dia)
    operacion(USUARIO, 'OrdenCreada', '500', ticker='MSFT')
    operacion(USUARIO, 'OrdenCancelada', ticker='MSFT')
    operacion(USUARIO, 'DEPOSITO', '20000', ticker='')
    operacion(OTRO, 'OrdenCreada', '1000')
    operacion(OTRO, 'OrdenEjecutada', '1000')
    operacion(TERCERO, 'RETIRO', '300', ticker='')
    # Fuera de un periodo de 30 días.
    operacion(OTRO, 'OrdenEjecutada', '99999', hace_dias=60)
    ahora = timezone.now()
    Anomalia.objects.create(usuario_id=USUARIO, regla='ORDEN_MONTO_ELEVADO', detectada_en=ahora,
                            ventana_desde=ahora, ventana_hasta=ahora, explicacion='Orden por 10,000.00 USD',
                            evento_origen=uuid.uuid4(), evento_anomalia=uuid.uuid4(),
                            estado=Anomalia.Estado.CONFIRMADA)
    Restriccion.objects.create(usuario_id=USUARIO, motivo='Volumen atípico', horas=4, restringida_en=ahora,
                               vence_en=ahora + timedelta(hours=4), evento_restriccion=uuid.uuid4())
    CasoFraude.objects.create(numero=1, usuario_id=USUARIO, origen=CasoFraude.Origen.MANUAL, resumen='Revisar',
                              abierto_en=ahora, actualizado_en=ahora)


class AlmacenFijo:
    """Devuelve los registros dados (del más reciente al más antiguo, como ``buscar``)."""

    def __init__(self, registros=None, fallo=None):
        self.registros = registros or []
        self.fallo = fallo
        self.filtro = None

    def buscar(self, filtro, limite, antes=None):
        if self.fallo:
            raise self.fallo
        self.filtro = filtro
        return self.registros[:limite]


def registros_orden():
    def r(secuencia, tipo, orden, **evento):
        return {'secuencia': secuencia, 'tipo': tipo, 'ordenId': orden, 'ticker': 'AAPL',
                'ocurridoEn': '2026-11-27T15:00:00+00:00', 'usuarioId': USUARIO, 'evento': evento}
    return [
        r(5, 'OrdenEjecutada', ORDEN_CERRADA),
        r(4, 'OrdenEstadoCambiado', ORDEN_ABIERTA, estadoNuevo='EN_REVISION'),
        r(3, 'OrdenCreada', ORDEN_ABIERTA),
        r(2, 'OrdenCreada', ORDEN_CERRADA),
        {'secuencia': 1, 'tipo': 'SaldoActualizado', 'usuarioId': USUARIO, 'ocurridoEn': '2026-11-27T14:00:00+00:00',
         'evento': {}},
    ]


@mock.patch('cumplimiento.casos.cedula_de', return_value='1012345678')
class ActividadUsuarioTests(TestCase):
    def setUp(self):
        sembrar()

    def pedir(self, almacen_falso, **parametros):
        with mock.patch('cumplimiento.vistas_reportes.almacen', return_value=almacen_falso):
            return self.client.get(f'/auditoria/usuarios/{USUARIO}/actividad', parametros, **h())

    def test_compara_con_el_promedio_de_los_usuarios_activos(self, _cedula):
        almacen = AlmacenFijo(registros_orden())
        r = self.pedir(almacen, dias=30)
        self.assertEqual(r.status_code, 200, r.content)
        datos = r.json()
        self.assertEqual(datos['numeroDocumento'], '1012345678')
        self.assertEqual(datos['periodo']['dias'], 30)
        self.assertEqual(datos['usuariosActivos'], 3)
        suyas = datos['usuario']
        self.assertEqual((suyas['ordenes'], suyas['ejecuciones'], suyas['cancelaciones']), (4, 3, 1))
        self.assertEqual(suyas['montoEjecutado'], '30000.00')
        self.assertEqual((suyas['depositos'], suyas['montoDepositado']), (1, '20000.00'))
        self.assertEqual((suyas['tickers'], suyas['diasActivos']), (2, 3))
        # Plataforma: 5 órdenes y 31,000 ejecutados entre 3 usuarios activos.
        self.assertEqual(datos['promedioPlataforma']['ordenes'], '1.67')
        self.assertEqual(datos['promedioPlataforma']['montoEjecutado'], '10333.33')
        self.assertEqual(datos['factores']['montoEjecutado'], 2.9)
        self.assertEqual(len(datos['serie']), 30)
        self.assertEqual(datos['serie'][-1]['ordenes'], 2)
        self.assertEqual(datos['serie'][-1]['montoEjecutado'], '10000.00')
        self.assertEqual(datos['tickers'][0], {'ticker': 'AAPL', 'operaciones': 6})
        # Órdenes desde la cadena: la última vista primero, con su estado.
        self.assertEqual(almacen.filtro.usuario_id, USUARIO)
        ordenes = {o['ordenId']: o for o in datos['ordenes']}
        self.assertEqual((ordenes[ORDEN_ABIERTA]['estado'], ordenes[ORDEN_ABIERTA]['abierta']), ('EN_REVISION', True))
        self.assertEqual((ordenes[ORDEN_CERRADA]['estado'], ordenes[ORDEN_CERRADA]['abierta']), ('EJECUTADA', False))
        self.assertEqual(ordenes[ORDEN_CERRADA]['eventos'], 2)
        self.assertEqual((datos['ordenesAbiertas'], datos['trazaParcial']), (1, False))
        self.assertEqual(datos['anomalias']['total'], 1)
        self.assertEqual(datos['anomalias']['porEstado'], {'CONFIRMADA': 1})
        self.assertEqual(datos['anomalias']['recientes'][0]['nombreRegla'], 'Orden de monto elevado')
        self.assertTrue(datos['restriccion']['vigente'])
        self.assertEqual((datos['casoFraude']['numero'], datos['casoFraude']['activo']), (1, True))

    def test_sin_elasticsearch_entrega_la_actividad_con_traza_parcial(self, _cedula):
        datos = self.pedir(AlmacenFijo(fallo=TransportError('caído'))).json()
        self.assertIsNone(datos['ordenes'])
        self.assertIsNone(datos['ordenesAbiertas'])
        self.assertTrue(datos['trazaParcial'])
        self.assertEqual(datos['usuario']['ordenes'], 4)

    def test_usuario_sin_actividad_y_plataforma_vacia(self, _cedula):
        ActividadOperacion.objects.all().delete()
        with mock.patch('cumplimiento.vistas_reportes.almacen', return_value=AlmacenFijo()):
            datos = self.client.get(f'/auditoria/usuarios/{TERCERO}/actividad', **h('ADMINISTRADOR', ADMIN))
        self.assertEqual(datos.status_code, 200)
        cuerpo = datos.json()
        self.assertEqual(cuerpo['usuariosActivos'], 0)
        self.assertEqual(cuerpo['promedioPlataforma']['ordenes'], '0.00')
        self.assertIsNone(cuerpo['factores']['ordenes'])
        self.assertIsNone(cuerpo['restriccion'])
        self.assertIsNone(cuerpo['casoFraude'])

    def test_parametros_y_permisos(self, _cedula):
        for dias in ('0', '366', 'x'):
            self.assertEqual(self.client.get(f'/auditoria/usuarios/{USUARIO}/actividad', {'dias': dias},
                                             **h()).status_code, 400)
        self.assertEqual(self.client.get(f'/auditoria/usuarios/{USUARIO}/actividad',
                                         **h('JUNTA_DIRECTIVA')).status_code, 403)
        self.assertEqual(self.client.get(f'/auditoria/usuarios/{USUARIO}/actividad',
                                         HTTP_X_USUARIO_ROLES='OFICIAL_CUMPLIMIENTO').status_code, 401)
        self.assertEqual(self.client.get('/auditoria/usuarios/no-es-uuid/actividad', **h()).status_code, 404)


@mock.patch('cumplimiento.casos.cedula_de', return_value='1012345678')
class ReportesTests(TestCase):
    def setUp(self):
        sembrar()

    def generar(self, cuerpo, roles='OFICIAL_CUMPLIMIENTO', usuario=str(OFICIAL)):
        return self.client.post('/auditoria/reportes', json.dumps(cuerpo), content_type='application/json',
                                **h(roles, usuario))

    def test_reporte_de_la_plataforma(self, _cedula):
        r = self.generar({})
        self.assertEqual(r.status_code, 201, r.content)
        reporte = r.json()
        self.assertEqual((reporte['numero'], reporte['generadoPor']), (1, str(OFICIAL)))
        self.assertEqual(reporte['generadoRoles'], ['OFICIAL_CUMPLIMIENTO'])
        contenido = reporte['contenido']
        self.assertEqual(contenido['periodo']['dias'], 30)
        self.assertIsNone(contenido['usuario'])
        self.assertEqual((contenido['resumen']['ordenes'], contenido['resumen']['usuariosActivos']), (5, 3))
        self.assertEqual(contenido['resumen']['montoEjecutado'], '31000.00')
        destacados = contenido['comparacion']['destacados']
        self.assertEqual([d['usuarioId'] for d in destacados], [USUARIO, OTRO])
        self.assertEqual(destacados[0]['vecesElPromedio'], 2.9)
        self.assertEqual(contenido['anomalias']['total'], 1)
        self.assertEqual(contenido['anomalias']['porRegla'][0]['confirmadas'], 1)
        self.assertEqual(contenido['casosFraude'], {'total': 1, 'porEstado': {'ABIERTO': 1}})
        self.assertEqual(contenido['restricciones'], {'total': 1, 'porOrigen': {'MANUAL': 1}})
        self.assertEqual(reporte['huella'], reportes.huella(contenido))
        self.assertEqual((reporte['ordenes'], reporte['montoEjecutado'], reporte['anomalias']), (5, '31000.00', 1))

    def test_reporte_de_un_usuario_y_su_comparacion(self, _cedula):
        hoy = timezone.now().date()
        r = self.generar({'usuarioId': USUARIO, 'desde': (hoy - timedelta(days=6)).isoformat(),
                          'hasta': hoy.isoformat()}, 'ADMINISTRADOR', ADMIN)
        self.assertEqual(r.status_code, 201, r.content)
        contenido = r.json()['contenido']
        self.assertEqual(contenido['usuario'], {'usuarioId': USUARIO, 'numeroDocumento': '1012345678'})
        self.assertEqual(contenido['periodo']['dias'], 7)
        self.assertEqual(contenido['resumen']['ordenes'], 4)
        self.assertEqual(contenido['comparacion']['factores']['ordenes'], 2.4)
        self.assertEqual(contenido['comparacion']['destacados'], [])

    def test_reporte_por_cedula(self, cedula_de):
        with mock.patch('cumplimiento.casos.usuarios_con_cedula', return_value=[uuid.UUID(USUARIO)]) as buscar:
            r = self.generar({'cedula': ' 1012345678 '})
        self.assertEqual(r.status_code, 201, r.content)
        buscar.assert_called_once_with('1012345678')
        cedula_de.assert_not_called()  # la cédula ya se conoce: no se vuelve a pedir a ms01
        self.assertEqual(r.json()['contenido']['usuario'], {'usuarioId': USUARIO, 'numeroDocumento': '1012345678'})
        self.assertEqual(r.json()['usuario']['usuarioId'], USUARIO)
        # Con cédula y usuario a la vez, deben coincidir.
        with mock.patch('cumplimiento.casos.usuarios_con_cedula', return_value=[uuid.UUID(USUARIO)]):
            self.assertEqual(self.generar({'cedula': '1012345678', 'usuarioId': USUARIO}).status_code, 201)

    def test_cedula_que_no_sirve(self, _cedula):
        casos_cedula = [
            ({'cedula': '1*2'}, [], 'de 4 a 20 letras o números'),
            ({'cedula': '999999'}, [], 'no hay un usuario con esa cédula'),
            ({'cedula': '1012345678', 'usuarioId': OTRO}, [uuid.UUID(USUARIO)], 'no corresponde al usuario indicado'),
            ({'cedula': '1012345678'}, [uuid.UUID(USUARIO), uuid.UUID(OTRO)], 'varios usuarios tienen esa cédula'),
        ]
        for cuerpo, encontrados, motivo in casos_cedula:
            with mock.patch('cumplimiento.casos.usuarios_con_cedula', return_value=encontrados):
                r = self.generar(cuerpo)
            self.assertEqual((r.status_code, r.json()['error']), (400, 'DATOS_INVALIDOS'), cuerpo)
            self.assertIn(motivo, r.json()['campos']['cedula'])
        self.assertEqual(ReporteAuditoria.objects.count(), 0)

    def test_cedula_guardada_en_un_caso_de_fraude(self, _cedula):
        # ms01/db06 no lo encuentran, pero un caso de fraude tiene guardada esa cédula.
        CasoFraude.objects.update(numero_documento='77777777')
        usuario = str(CasoFraude.objects.get().usuario_id)
        with mock.patch('cumplimiento.casos.usuarios_con_cedula', return_value=[]):
            r = self.generar({'cedula': '77777777'})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['usuario']['usuarioId'], usuario)

    def test_historial_y_descargas(self, _cedula):
        primero = self.generar({}).json()
        self.generar({'usuarioId': OTRO}, 'ADMINISTRADOR', ADMIN)
        lista = self.client.get('/auditoria/reportes', {'limite': 1}, **h()).json()
        self.assertEqual((lista['total'], len(lista['reportes'])), (2, 1))
        self.assertEqual(lista['reportes'][0]['numero'], 2)
        self.assertEqual(lista['reportes'][0]['generadoPor'], ADMIN)
        vacia = self.client.get('/auditoria/reportes', {'pagina': 9}, **h()).json()
        self.assertEqual(vacia['reportes'], [])
        self.assertEqual(self.client.get('/auditoria/reportes', {'limite': 0}, **h()).status_code, 400)

        ruta = f'/auditoria/reportes/{primero["id"]}'
        self.assertEqual(self.client.get(ruta, **h()).json()['huella'], primero['huella'])
        csv = self.client.get(ruta, {'formato': 'csv'}, **h())
        self.assertEqual(csv['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('reporte-auditoria-1.csv', csv['Content-Disposition'])
        self.assertEqual(csv['X-Huella-Reporte'], primero['huella'])
        texto = csv.content.decode('utf-8')
        self.assertTrue(texto.startswith('﻿Reporte de auditoría N.º 1'))
        self.assertIn('Operaciones anómalas;1', texto)
        self.assertIn(f'{USUARIO};4;3;30000.00;2.9', texto)
        documento = self.client.get(ruta, {'formato': 'PDF'}, **h())
        self.assertEqual(documento['Content-Type'], 'application/pdf')
        self.assertTrue(documento.content.startswith(b'%PDF-1.4'))
        self.assertTrue(documento.content.rstrip().endswith(b'%%EOF'))
        self.assertIn('Resumen de actividad'.encode('cp1252'), documento.content)
        self.assertEqual(self.client.get(ruta, {'formato': 'xml'}, **h()).status_code, 400)
        self.assertEqual(self.client.get(f'/auditoria/reportes/{uuid.uuid4()}', **h()).status_code, 404)

    def test_csv_de_un_usuario(self, _cedula):
        reporte = self.generar({'usuarioId': USUARIO}).json()
        texto = self.client.get(f'/auditoria/reportes/{reporte["id"]}', {'formato': 'csv'}, **h()).content.decode()
        self.assertIn('(cédula 1012345678)', texto)
        self.assertIn('Métrica;Usuario;Promedio;Veces el promedio', texto)

    def test_datos_invalidos_y_permisos(self, _cedula):
        hoy = timezone.now().date()
        casos = [
            {'desde': 'ayer'},
            {'usuarioId': 'x'},
            {'desde': hoy.isoformat(), 'hasta': (hoy - timedelta(days=1)).isoformat()},
            {'hasta': (hoy + timedelta(days=1)).isoformat()},
            {'desde': (hoy - timedelta(days=400)).isoformat()},
        ]
        for cuerpo in casos:
            r = self.generar(cuerpo)
            self.assertEqual((r.status_code, r.json()['error']), (400, 'DATOS_INVALIDOS'), cuerpo)
        r = self.client.post('/auditoria/reportes', '[1]', content_type='application/json', **h())
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.generar({}, 'JUNTA_DIRECTIVA').status_code, 403)
        self.assertEqual(self.client.delete('/auditoria/reportes', **h()).status_code, 405)
        self.assertEqual(ReporteAuditoria.objects.count(), 0)

    def test_numero_repetido_se_reintenta(self, _cedula):
        periodo = actividad.ultimos_dias(30, timezone.now())
        original = ReporteAuditoria.objects.create
        llamadas = []

        def choca_una_vez(**datos):
            llamadas.append(datos['numero'])
            if len(llamadas) == 1:
                raise IntegrityError('numero repetido')
            return original(**datos)

        with mock.patch.object(ReporteAuditoria.objects, 'create', side_effect=choca_una_vez):
            reporte = reportes.generar(periodo, None, OFICIAL, {'OFICIAL_CUMPLIMIENTO'}, timezone.now())
        self.assertEqual((reporte.numero, len(llamadas)), (1, 2))
        with mock.patch.object(ReporteAuditoria.objects, 'create', side_effect=IntegrityError('siempre')):
            with self.assertRaises(IntegrityError):
                reportes.generar(periodo, None, OFICIAL, set(), timezone.now())


class PdfTests(SimpleTestCase):
    def test_parte_lineas_largas_y_pagina(self):
        lineas = [pdf.Linea('Título', titulo=True)] + [pdf.Linea(f'Línea {i} ' + 'x' * 20 + ' (ñ) \\')
                                                        for i in range(120)]
        lineas.append(pdf.Linea('palabra ' * 40))
        lineas.append(pdf.Linea('y' * 230))
        documento = pdf.documento(lineas, 'Prueba', 'Pie')
        self.assertTrue(documento.startswith(b'%PDF-1.4'))
        self.assertIn(b'/Count 3', documento)
        self.assertIn('(ñ\\) \\\\'.encode('cp1252'), documento)
        self.assertIn(b'P\xe1gina 3 de 3', documento)

    def test_documento_vacio_tiene_una_pagina(self):
        self.assertIn(b'/Count 1', pdf.documento([], 'Vacío', 'Pie'))


class PeriodoTests(SimpleTestCase):
    def test_periodos(self):
        ahora = datetime(2026, 11, 27, 23, 30, tzinfo=UTC)
        p = actividad.ultimos_dias(7, ahora)
        self.assertEqual((p.desde.date(), p.hasta.date(), p.dias), (date(2026, 11, 21), date(2026, 11, 28), 7))
        q = actividad.entre_fechas(date(2026, 11, 1), date(2026, 11, 30))
        self.assertEqual(q.dias, 30)
        self.assertEqual(q.a_json()['hasta'], '2026-12-01T00:00:00.000000Z')

"""API de anomalías (/cumplimiento/alertas) y reglas (/admin/reglas-anomalia), S6-07."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from unittest import mock

from django.test import TestCase

from cumplimiento import deteccion
from cumplimiento.models import Anomalia, ReglaAnomalia

from .test_deteccion import USUARIO, configurar, orden

OFICIAL = '33333333-3333-4333-8333-333333333333'
ADMIN = '44444444-4444-4444-8444-444444444444'


def cabeceras(roles, usuario=OFICIAL):
    return {'HTTP_X_USUARIO_ID': usuario, 'HTTP_X_USUARIO_ROLES': roles}


CEDULA_USUARIO = '1012345678'

# La cédula se resuelve contra ms01 (cedula_de). En las pruebas se simula para no hacer
# red (ni al detectar/abrir casos en setUp, ni al serializar las anomalías): solo el usuario
# de la anomalía principal (USUARIO) tiene cédula; el resto, cadena vacía.
_CEDULAS = {uuid.UUID(USUARIO): CEDULA_USUARIO}


class AlertasTests(TestCase):
    def setUp(self):
        # El parche se inicia antes de procesar: detectar una anomalía puede abrir un caso,
        # que resolvería la cédula contra ms01 (red) y colgaría/ralentizaría la prueba.
        parche = mock.patch('cumplimiento.casos.cedula_de', side_effect=lambda uid: _CEDULAS.get(uid, ''))
        parche.start()
        self.addCleanup(parche.stop)
        configurar('VOLUMEN_ATIPICO', activa=False)
        for i in range(10):
            deteccion.procesar(orden(i * 0.1))
        self.anomalia = Anomalia.objects.get()
        otra = Anomalia.objects.create(
            usuario_id=uuid.uuid4(), regla='VOLUMEN_ATIPICO', detectada_en=datetime(2026, 11, 1, tzinfo=UTC),
            ventana_desde=datetime(2026, 11, 1, tzinfo=UTC) - timedelta(hours=1),
            ventana_hasta=datetime(2026, 11, 1, tzinfo=UTC), explicacion='Ejecutó…', evento_origen=uuid.uuid4(),
            evento_anomalia=uuid.uuid4(), estado=Anomalia.Estado.DESCARTADA)
        self.otra = otra

    def test_lista_la_mas_reciente_primero(self):
        datos = self.client.get('/cumplimiento/alertas', **cabeceras('OFICIAL_CUMPLIMIENTO')).json()
        self.assertEqual([a['id'] for a in datos['alertas']], [str(self.anomalia.id), str(self.otra.id)])
        self.assertEqual((datos['total'], datos['paginas'], datos['nuevas']), (2, 1, 1))
        primera = datos['alertas'][0]
        self.assertEqual(primera['nombreRegla'], 'Ráfaga de órdenes')
        self.assertEqual(primera['restriccion']['origen'], 'AUTOMATICA')
        self.assertIn('Creó 10 órdenes', primera['explicacion'])
        # S7-06: cada anomalía trae la cédula del usuario (la que no la tiene, None).
        self.assertEqual(primera['numeroDocumento'], CEDULA_USUARIO)
        self.assertIsNone(datos['alertas'][1]['numeroDocumento'])

    def test_filtra_por_cedula(self):
        with mock.patch('cumplimiento.casos.usuarios_con_cedula',
                        return_value=[uuid.UUID(USUARIO)]) as buscar:
            datos = self.client.get(f'/cumplimiento/alertas?cedula={CEDULA_USUARIO}',
                                    **cabeceras('OFICIAL_CUMPLIMIENTO')).json()
        buscar.assert_called_once_with(CEDULA_USUARIO)
        self.assertEqual([a['id'] for a in datos['alertas']], [str(self.anomalia.id)])

    def test_filtros_y_paginacion(self):
        def ids(consulta):
            datos = self.client.get(f'/cumplimiento/alertas?{consulta}', **cabeceras('ADMINISTRADOR')).json()
            return [a['id'] for a in datos['alertas']]
        self.assertEqual(ids('estado=nueva'), [str(self.anomalia.id)])
        self.assertEqual(ids(f'usuario={USUARIO}'), [str(self.anomalia.id)])
        self.assertEqual(ids('regla=volumen_atipico'), [str(self.otra.id)])
        self.assertEqual(ids('limite=1&pagina=2'), [str(self.otra.id)])
        self.assertEqual(ids('limite=1&pagina=9'), [])

    def test_filtros_invalidos(self):
        for consulta, campo in {'estado=X': 'estado', 'usuario=1': 'usuario', 'regla=X': 'regla',
                                'limite=0': 'pagina', 'pagina=x': 'pagina'}.items():
            with self.subTest(consulta):
                r = self.client.get(f'/cumplimiento/alertas?{consulta}', **cabeceras('OFICIAL_CUMPLIMIENTO'))
                self.assertEqual(r.status_code, 400)
                self.assertIn(campo, r.json()['campos'])

    def test_permisos(self):
        self.assertEqual(self.client.get('/cumplimiento/alertas').status_code, 401)
        self.assertEqual(self.client.get('/cumplimiento/alertas', **cabeceras('INVERSIONISTA')).status_code, 403)
        ruta = f'/cumplimiento/alertas/{self.anomalia.id}'
        r = self.client.patch(ruta, json.dumps({'estado': 'CONFIRMADA'}), content_type='application/json',
                              **cabeceras('ADMINISTRADOR', ADMIN))
        self.assertEqual(r.status_code, 403)

    def test_detalle_e_investigacion(self):
        ruta = f'/cumplimiento/alertas/{self.anomalia.id}'
        self.assertEqual(self.client.get(ruta, **cabeceras('ADMINISTRADOR', ADMIN)).json()['estado'], 'NUEVA')
        r = self.client.patch(ruta, json.dumps({'estado': 'EN_INVESTIGACION', 'notas': ' Revisar con el broker. '}),
                              content_type='application/json', **cabeceras('OFICIAL_CUMPLIMIENTO'))
        self.assertEqual(r.status_code, 200)
        datos = r.json()
        self.assertEqual((datos['estado'], datos['notas'], datos['revisadaPor']),
                         ('EN_INVESTIGACION', 'Revisar con el broker.', OFICIAL))
        r = self.client.patch(ruta, json.dumps({'estado': 'CONFIRMADA'}), content_type='application/json',
                              **cabeceras('OFICIAL_CUMPLIMIENTO'))
        self.assertEqual(r.json()['notas'], 'Revisar con el broker.')

    def test_investigacion_invalida(self):
        ruta = f'/cumplimiento/alertas/{self.anomalia.id}'
        for cuerpo, campo in (({'estado': 'NUEVA'}, 'estado'), ({'notas': 5}, 'notas'), ({}, 'estado'),
                              ({'notas': 'x' * 2001}, 'notas')):
            with self.subTest(cuerpo):
                r = self.client.patch(ruta, json.dumps(cuerpo), content_type='application/json',
                                      **cabeceras('OFICIAL_CUMPLIMIENTO'))
                self.assertEqual(r.status_code, 400)
                self.assertIn(campo, r.json()['campos'])
        r = self.client.patch(ruta, 'no-json', content_type='application/json', **cabeceras('OFICIAL_CUMPLIMIENTO'))
        self.assertEqual(r.json()['error'], 'CUERPO_INVALIDO')

    def test_no_existe(self):
        r = self.client.get(f'/cumplimiento/alertas/{uuid.uuid4()}', **cabeceras('OFICIAL_CUMPLIMIENTO'))
        self.assertEqual(r.status_code, 404)


class ReglasTests(TestCase):
    def test_lista_con_defectos(self):
        datos = self.client.get('/admin/reglas-anomalia', **cabeceras('ADMINISTRADOR', ADMIN)).json()
        reglas = {r['codigo']: r for r in datos['reglas']}
        self.assertEqual(set(reglas), {
            'RAFAGA_ORDENES', 'VOLUMEN_ATIPICO', 'ORDEN_MONTO_ELEVADO', 'CANCELACIONES_MASIVAS',
            'RETIRO_TRAS_DEPOSITO'})
        rafaga = reglas['RAFAGA_ORDENES']
        self.assertTrue(rafaga['activa'])
        self.assertEqual(rafaga['parametros']['max_ordenes'], 10)
        self.assertEqual(rafaga['esquema']['horas_restriccion']['maximo'], 24)
        self.assertIsNone(rafaga['actualizadaEn'])
        self.assertEqual(self.client.get('/admin/reglas-anomalia', **cabeceras('OFICIAL_CUMPLIMIENTO')).status_code,
                         200)

    def test_configurar(self):
        ruta = '/admin/reglas-anomalia/rafaga_ordenes'
        r = self.client.put(ruta, json.dumps({'activa': False, 'parametros': {'max_ordenes': 25}}),
                            content_type='application/json', **cabeceras('ADMINISTRADOR', ADMIN))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()['activa'])
        self.assertEqual(r.json()['actualizadaPor'], ADMIN)
        # Un segundo PUT parcial conserva lo anterior.
        r = self.client.put(ruta, json.dumps({'parametros': {'ventana_minutos': 5}}),
                            content_type='application/json', **cabeceras('ADMINISTRADOR', ADMIN))
        self.assertEqual((r.json()['parametros']['max_ordenes'], r.json()['parametros']['ventana_minutos']), (25, 5))
        self.assertFalse(ReglaAnomalia.objects.get().activa)
        self.assertEqual(self.client.get(ruta, **cabeceras('ADMINISTRADOR', ADMIN)).json()['parametros']['max_ordenes'],
                         25)

    def test_configurar_invalido_y_permisos(self):
        ruta = '/admin/reglas-anomalia/RAFAGA_ORDENES'
        r = self.client.put(ruta, json.dumps({'activa': 'si', 'parametros': {'max_ordenes': 0}}),
                            content_type='application/json', **cabeceras('ADMINISTRADOR', ADMIN))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(set(r.json()['campos']), {'activa', 'max_ordenes'})
        r = self.client.put(ruta, 'x', content_type='application/json', **cabeceras('ADMINISTRADOR', ADMIN))
        self.assertEqual(r.json()['error'], 'CUERPO_INVALIDO')
        r = self.client.put(ruta, '{}', content_type='application/json', **cabeceras('OFICIAL_CUMPLIMIENTO'))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.get('/admin/reglas-anomalia/NO_EXISTE', **cabeceras('ADMINISTRADOR', ADMIN))
                         .status_code, 404)
        self.assertEqual(self.client.get('/admin/reglas-anomalia', **cabeceras('INVERSIONISTA')).status_code, 403)

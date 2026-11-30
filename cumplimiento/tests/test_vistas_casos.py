"""API de casos de fraude (S7-08, AUD-312): permisos por rol (la junta solo consulta),
filtros, detalle con historial y acciones."""

import json
import uuid
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from cumplimiento import casos
from cumplimiento.models import CasoFraude

from .test_casos import OFICIAL, anomalia
from .test_deteccion import OTRO, USUARIO

ADMIN = '44444444-4444-4444-8444-444444444444'
JUNTA = '55555555-5555-4555-8555-555555555555'


def h(roles, usuario=str(OFICIAL)):
    return {'HTTP_X_USUARIO_ID': usuario, 'HTTP_X_USUARIO_ROLES': roles}


@mock.patch('cumplimiento.casos.cedula_de', return_value='1012345678')
class CasosApiTests(TestCase):
    def setUp(self):
        self.anomalia = anomalia()
        nombre = mock.patch('cumplimiento.casos.nombre_de', return_value='Ana Pérez')
        self.nombre_de = nombre.start()
        self.addCleanup(nombre.stop)

    def post(self, ruta, cuerpo, roles='OFICIAL_CUMPLIMIENTO'):
        return self.client.post(ruta, json.dumps(cuerpo), content_type='application/json', **h(roles))

    def abrir(self):
        r = self.post('/cumplimiento/casos-fraude', {'usuarioId': USUARIO, 'resumen': 'Órdenes muy grandes',
                                                     'anomalias': [str(self.anomalia.id)]})
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    def test_abrir_y_consultar(self, _cedula):
        caso = self.abrir()
        self.assertEqual((caso['numero'], caso['estado'], caso['numeroDocumento']), (1, 'ABIERTO', '1012345678'))
        self.assertEqual(caso['totalAnomalias'], 1)
        self.assertEqual(caso['historial'][0]['tipo'], 'APERTURA')
        self.assertEqual(caso['transiciones'], ['EN_INVESTIGACION', 'CONFIRMADO', 'DESCARTADO'])
        lista = self.client.get('/cumplimiento/casos-fraude', **h('JUNTA_DIRECTIVA', JUNTA)).json()
        self.assertEqual(lista['total'], 1)
        self.assertEqual(lista['porEstado']['ABIERTO'], 1)
        self.assertFalse(lista['puedeGestionar'])
        self.assertEqual(lista['casos'][0]['totalAnomalias'], 1)
        detalle = self.client.get(f'/cumplimiento/casos-fraude/{caso["id"]}', **h('ADMINISTRADOR', ADMIN)).json()
        self.assertTrue(detalle['puedeGestionar'])
        self.assertEqual(detalle['anomalias'][0]['id'], str(self.anomalia.id))
        # Abrir otro para el mismo usuario: 409.
        r = self.post('/cumplimiento/casos-fraude', {'usuarioId': USUARIO, 'resumen': 'Otra vez'})
        self.assertEqual((r.status_code, r.json()['casoId']), (409, caso['id']))

    def test_el_nombre_sale_solo_en_el_detalle(self, _cedula):
        caso = self.abrir()
        self.assertEqual(caso['nombre'], 'Ana Pérez')
        for roles, usuario in (('OFICIAL_CUMPLIMIENTO', str(OFICIAL)), ('ADMINISTRADOR', ADMIN),
                               ('JUNTA_DIRECTIVA', JUNTA)):
            detalle = self.client.get(f'/cumplimiento/casos-fraude/{caso["id"]}', **h(roles, usuario)).json()
            self.assertEqual(detalle['nombre'], 'Ana Pérez', roles)
        lista = self.client.get('/cumplimiento/casos-fraude', **h('OFICIAL_CUMPLIMIENTO')).json()
        self.assertNotIn('nombre', lista['casos'][0])
        # Sin nombre en ms01 (no responde o no lo tiene): null, el detalle se muestra igual.
        self.nombre_de.return_value = ''
        detalle = self.client.get(f'/cumplimiento/casos-fraude/{caso["id"]}', **h('OFICIAL_CUMPLIMIENTO')).json()
        self.assertIsNone(detalle['nombre'])

    def test_caso_viejo_sin_cedula_la_resuelve_al_consultar(self, _cedula):
        # Caso abierto antes de resolver contra ms01: columna numero_documento vacía.
        viejo = CasoFraude.objects.create(
            numero=99, usuario_id=uuid.UUID(OTRO), numero_documento='', origen=CasoFraude.Origen.MANUAL,
            resumen='Caso viejo sin cédula', abierto_en=timezone.now(), actualizado_en=timezone.now())
        detalle = self.client.get(f'/cumplimiento/casos-fraude/{viejo.id}', **h('OFICIAL_CUMPLIMIENTO')).json()
        # Se resuelve al momento (cedula_de mockeado): ya no sale "No registrada".
        self.assertEqual(detalle['numeroDocumento'], '1012345678')

    def test_acciones(self, _cedula):
        caso = self.abrir()
        ruta = f'/cumplimiento/casos-fraude/{caso["id"]}/acciones'
        self.assertEqual(self.post(ruta, {'tipo': 'NOTA', 'nota': 'Revisar'}).status_code, 201)
        r = self.post(ruta, {'tipo': 'CAMBIO_ESTADO', 'estado': 'CONFIRMADO', 'nota': 'Lavado'}, 'ADMINISTRADOR')
        self.assertEqual(r.status_code, 201)
        datos = r.json()
        self.assertTrue(datos['fraudulento'])
        self.assertEqual(datos['restriccion']['origen'], 'FRAUDE')
        self.assertIsNone(datos['restriccion']['venceEn'])
        self.assertFalse(datos['restriccion']['vencida'])
        self.assertEqual([a['tipo'] for a in datos['historial']], ['APERTURA', 'NOTA', 'CAMBIO_ESTADO'])
        self.assertEqual(self.post(ruta, {'tipo': 'CAMBIO_ESTADO', 'estado': 'EN_INVESTIGACION'}).status_code, 409)
        fraude = self.client.get(f'/cumplimiento/usuarios/{USUARIO}/fraude', **h('JUNTA_DIRECTIVA', JUNTA)).json()
        self.assertTrue(fraude['fraudulento'])
        self.assertEqual(fraude['casoConfirmado']['numero'], 1)
        self.assertIsNone(fraude['casoActivo'])

    def test_vincular_anomalia(self, _cedula):
        caso = self.abrir()
        ruta = f'/cumplimiento/casos-fraude/{caso["id"]}/acciones'
        otra = anomalia(minutos=3)
        ajena = anomalia(usuario=OTRO)
        self.assertEqual(self.post(ruta, {'tipo': 'VINCULAR_ANOMALIA', 'anomaliaId': str(otra.id)}).status_code, 201)
        self.assertEqual(self.post(ruta, {'tipo': 'VINCULAR_ANOMALIA', 'anomaliaId': str(otra.id)}).status_code, 409)
        self.assertEqual(self.post(ruta, {'tipo': 'VINCULAR_ANOMALIA', 'anomaliaId': str(ajena.id)}).status_code, 400)

    def test_errores(self, _cedula):
        caso = self.abrir()
        ruta = f'/cumplimiento/casos-fraude/{caso["id"]}/acciones'
        self.assertEqual(self.post(ruta, {'tipo': 'NOTA'}, 'JUNTA_DIRECTIVA').status_code, 403)
        self.assertEqual(self.post('/cumplimiento/casos-fraude', {}, 'JUNTA_DIRECTIVA').status_code, 403)
        self.assertEqual(self.client.get('/cumplimiento/casos-fraude', **h('INVERSIONISTA')).status_code, 403)
        self.assertEqual(self.post(ruta, {'tipo': 'X'}).status_code, 400)
        self.assertEqual(self.post(ruta, {'tipo': 'NOTA', 'nota': ''}).status_code, 400)
        self.assertEqual(self.post(ruta, {'tipo': 'CAMBIO_ESTADO', 'estado': 'CONFIRMADO'}).status_code, 400)
        self.assertEqual(self.client.post(ruta, 'x', content_type='application/json',
                                          **h('OFICIAL_CUMPLIMIENTO')).status_code, 400)
        falso = f'/cumplimiento/casos-fraude/{uuid.uuid4()}'
        self.assertEqual(self.client.get(falso, **h('ADMINISTRADOR', ADMIN)).status_code, 404)
        self.assertEqual(self.post(falso + '/acciones', {'tipo': 'NOTA', 'nota': 'x'}).status_code, 404)
        for cuerpo, campo in (({'resumen': 'abc12'}, 'usuarioId'),
                              ({'usuarioId': OTRO, 'resumen': 'abc12', 'anomalias': 'x'}, 'anomalias'),
                              ({'usuarioId': OTRO, 'resumen': 'abc12', 'anomalias': [str(self.anomalia.id)]},
                               'anomalias'),
                              ({'usuarioId': OTRO, 'resumen': 'x'}, 'resumen')):
            with self.subTest(cuerpo):
                r = self.post('/cumplimiento/casos-fraude', cuerpo)
                self.assertEqual(r.status_code, 400)
                self.assertIn(campo, r.json()['campos'])
        self.assertEqual(self.client.post('/cumplimiento/casos-fraude', '[]', content_type='application/json',
                                          **h('OFICIAL_CUMPLIMIENTO')).status_code, 400)

    def test_filtros(self, _cedula):
        self.abrir()
        casos.abrir(uuid.UUID(OTRO), 'Caso del otro usuario', OFICIAL)

        def numeros(consulta):
            datos = self.client.get(f'/cumplimiento/casos-fraude?{consulta}', **h('OFICIAL_CUMPLIMIENTO')).json()
            return [c['numero'] for c in datos['casos']]
        self.assertEqual(sorted(numeros('estado=abierto')), [1, 2])
        self.assertEqual(numeros(f'usuario={OTRO}'), [2])
        self.assertEqual(numeros('fraudulentos=true'), [])
        self.assertEqual(numeros('limite=1&pagina=5'), [])
        # Filtro por cédula (S7-06): coincide por el usuario. Aquí los dos casos tienen la
        # columna numero_documento='1012345678' (cedula_de mockeado), así que el filtro los
        # encuentra aunque usuarios_con_cedula (ms01) no aporte nada en la prueba.
        with mock.patch('cumplimiento.casos.usuarios_con_cedula', return_value=[]):
            self.assertEqual(sorted(numeros('cedula=1012345678')), [1, 2])
            self.assertEqual(numeros('cedula=0000000000'), [])
        for consulta in ('estado=X', 'usuario=1', 'limite=0'):
            with self.subTest(consulta):
                self.assertEqual(self.client.get(f'/cumplimiento/casos-fraude?{consulta}',
                                                 **h('OFICIAL_CUMPLIMIENTO')).status_code, 400)

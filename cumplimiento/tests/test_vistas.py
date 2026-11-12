import json
import uuid

from django.test import TestCase

from cumplimiento.models import EventoOutbox, Restriccion

USUARIO = '11111111-1111-4111-8111-111111111111'
ADMIN = '22222222-2222-4222-8222-222222222222'
BASE = f'/cumplimiento/usuarios/{USUARIO}'


class VistasRestriccionTest(TestCase):
    def _post(self, ruta, cuerpo=None, roles='ADMINISTRADOR', usuario=ADMIN, crudo=None):
        cabeceras = {}
        if usuario:
            cabeceras['HTTP_X_USUARIO_ID'] = usuario
        if roles:
            cabeceras['HTTP_X_USUARIO_ROLES'] = roles
        datos = crudo if crudo is not None else json.dumps(cuerpo or {})
        return self.client.post(ruta, data=datos, content_type='application/json', **cabeceras)

    def _get(self, ruta, roles='ADMINISTRADOR'):
        return self.client.get(ruta, HTTP_X_USUARIO_ID=ADMIN, HTTP_X_USUARIO_ROLES=roles)

    def test_restringir_201_y_consultar(self):
        r = self._post(f'{BASE}/restringir', {'motivo': 'Volumen atípico', 'horas': 4})

        self.assertEqual(r.status_code, 201)
        cuerpo = r.json()
        self.assertEqual(cuerpo['usuarioId'], USUARIO)
        self.assertEqual(cuerpo['horas'], 4)
        self.assertEqual(cuerpo['restringidaPor'], ADMIN)
        self.assertTrue(cuerpo['vigente'])
        self.assertFalse(cuerpo['vencida'])
        self.assertEqual(EventoOutbox.objects.get().tipo, 'UsuarioRestringido')

        consulta = self._get(f'{BASE}/restriccion', roles='OFICIAL_CUMPLIMIENTO')
        self.assertEqual(consulta.status_code, 200)
        self.assertEqual(consulta.json()['id'], cuerpo['id'])

    def test_sin_csrf_porque_es_api_detras_del_gateway(self):
        self.client = self.client_class(enforce_csrf_checks=True)
        r = self._post(f'{BASE}/restringir', {'motivo': 'Volumen atípico', 'horas': 4})
        self.assertEqual(r.status_code, 201)

    def test_restringir_dos_veces_409(self):
        self._post(f'{BASE}/restringir', {'motivo': 'Volumen atípico', 'horas': 4})
        r = self._post(f'{BASE}/restringir', {'motivo': 'Volumen atípico', 'horas': 4})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()['error'], 'YA_RESTRINGIDO')
        self.assertEqual(r.json()['restriccion']['horas'], 4)

    def test_datos_invalidos_400(self):
        r = self._post(f'{BASE}/restringir', {'motivo': 'x', 'horas': 30})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['error'], 'DATOS_INVALIDOS')
        self.assertIn('motivo', r.json()['campos'])
        for crudo in ('no es json', '[1, 2]'):
            with self.subTest(crudo=crudo):
                r = self._post(f'{BASE}/restringir', crudo=crudo)
                self.assertEqual(r.json()['error'], 'CUERPO_INVALIDO')
                r = self._post(f'{BASE}/levantar-restriccion', crudo=crudo)
                self.assertEqual(r.json()['error'], 'CUERPO_INVALIDO')
        r = self._post(f'{BASE}/levantar-restriccion', {'motivo': 'ab'})
        self.assertEqual(r.status_code, 400)

    def test_levantar_200(self):
        self._post(f'{BASE}/restringir', {'motivo': 'Volumen atípico', 'horas': 4}, roles='OFICIAL_CUMPLIMIENTO')

        r = self._post(f'{BASE}/levantar-restriccion', {'motivo': 'Investigación cerrada'})

        self.assertEqual(r.status_code, 200)
        cuerpo = r.json()
        self.assertEqual(cuerpo['usuarioId'], USUARIO)
        self.assertFalse(cuerpo['restriccion']['vigente'])
        self.assertEqual(cuerpo['restriccion']['levantadaPor'], ADMIN)
        self.assertEqual(cuerpo['restriccion']['eventoLevantamiento'], cuerpo['eventId'])
        self.assertEqual(self._get(f'{BASE}/restriccion').status_code, 404)

    def test_levantar_sin_cuerpo_ni_restriccion_200(self):
        r = self._post(f'{BASE}/levantar-restriccion', crudo='')
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json()['restriccion'])

    def test_consultar_sin_restriccion_404(self):
        r = self._get(f'{BASE}/restriccion')
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()['error'], 'SIN_RESTRICCION')

    def test_vencida_sigue_vigente_hasta_que_la_levanten(self):
        self._post(f'{BASE}/restringir', {'motivo': 'Volumen atípico', 'horas': 2})
        r = Restriccion.objects.get()
        r.vence_en = r.restringida_en  # ya venció
        r.save()

        cuerpo = self._get(f'{BASE}/restriccion').json()
        self.assertTrue(cuerpo['vigente'])
        self.assertTrue(cuerpo['vencida'])

    def test_sin_sesion_401_y_otro_rol_403(self):
        self.assertEqual(self._post(f'{BASE}/restringir', usuario=None).status_code, 401)
        self.assertEqual(self._post(f'{BASE}/restringir', usuario='no-uuid').status_code, 401)
        r = self._post(f'{BASE}/restringir', {'motivo': 'Volumen atípico', 'horas': 4}, roles='INVERSIONISTA')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self._get(f'{BASE}/restriccion', roles='COMISIONISTA').status_code, 403)
        self.assertFalse(EventoOutbox.objects.exists())

    def test_metodo_y_ruta(self):
        self.assertEqual(self._get(f'{BASE}/restringir').status_code, 405)
        r = self.client.get(f'/cumplimiento/usuarios/{uuid.uuid4().hex[:8]}/restriccion')
        self.assertEqual(r.status_code, 404)

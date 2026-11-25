from unittest import mock

from django.test import SimpleTestCase
from elasticsearch import ConnectionError as ErrorConexion

from auditoria import cadena
from auditoria.consumidor import Consumidor
from auditoria.registro import Registrador

from .apoyo import AlmacenMemoria, CanalFalso, Metodo, cuerpo, sobre

OFICIAL = {'HTTP_X_USUARIO_ID': 'u-1', 'HTTP_X_USUARIO_ROLES': 'OFICIAL_CUMPLIMIENTO'}


class VistasTests(SimpleTestCase):
    def setUp(self):
        self.almacen = AlmacenMemoria()
        consumidor = Consumidor(Registrador(self.almacen), espera_error=0)
        for i in range(5):
            consumidor.procesar(CanalFalso(), Metodo(i), None, cuerpo(sobre('OrdenCreada', minutos=i, ordenId='o-1')))
        parche = mock.patch('auditoria.views.almacen', return_value=self.almacen)
        parche.start()
        self.addCleanup(parche.stop)

    def test_sin_sesion_responde_401(self):
        respuesta = self.client.get('/auditoria/eventos')
        self.assertEqual(respuesta.status_code, 401)
        self.assertEqual(respuesta.json()['error'], 'NO_AUTENTICADO')

    def test_otro_rol_responde_403(self):
        respuesta = self.client.get('/auditoria/eventos', HTTP_X_USUARIO_ID='u-1',
                                    HTTP_X_USUARIO_ROLES='INVERSIONISTA,JUNTA_DIRECTIVA')
        self.assertEqual(respuesta.status_code, 403)

    def test_solo_get(self):
        self.assertEqual(self.client.post('/auditoria/eventos', **OFICIAL).status_code, 405)

    def test_lista_los_mas_recientes_primero_y_pagina(self):
        primera = self.client.get('/auditoria/eventos?limite=2', **OFICIAL).json()
        self.assertEqual([e['secuencia'] for e in primera['eventos']], [5, 4])
        self.assertEqual(primera['siguiente'], 4)
        self.assertEqual(primera['eventos'][0]['ordenId'], 'o-1')
        self.assertIn('hash', primera['eventos'][0])
        self.assertEqual(primera['eventos'][0]['evento']['tipo'], 'OrdenCreada')
        ultima = self.client.get('/auditoria/eventos?limite=2&antes=2', **OFICIAL).json()
        self.assertEqual([e['secuencia'] for e in ultima['eventos']], [1])
        self.assertIsNone(ultima['siguiente'])

    def test_la_pagina_que_termina_en_la_secuencia_1_no_tiene_siguiente(self):
        datos = self.client.get('/auditoria/eventos?limite=5', **OFICIAL).json()
        self.assertIsNone(datos['siguiente'])

    def test_parametros_invalidos(self):
        for consulta in ('limite=0', 'limite=500', 'limite=x', 'antes=0'):
            with self.subTest(consulta):
                respuesta = self.client.get(f'/auditoria/eventos?{consulta}', **OFICIAL)
                self.assertEqual(respuesta.status_code, 400)

    def test_verificacion_integra(self):
        datos = self.client.get('/auditoria/cadena/verificacion', **OFICIAL).json()
        self.assertTrue(datos['integra'])
        self.assertEqual(datos['revisados'], 5)
        self.assertEqual(datos['ultimaSecuencia'], 5)
        self.assertEqual(len(datos['ultimoHash']), 64)
        self.assertIsNone(datos['ruptura'])
        self.assertTrue(datos['verificadoEn'].endswith('Z'))

    def test_verificacion_rota(self):
        self.almacen.alterar(3, lambda doc: doc.update(tipo='OrdenCancelada'))
        datos = self.client.get('/auditoria/cadena/verificacion', **OFICIAL).json()
        self.assertFalse(datos['integra'])
        self.assertEqual(datos['ruptura']['secuencia'], 3)
        self.assertEqual(datos['ruptura']['motivo'], cadena.HASH_ALTERADO)
        self.assertEqual(datos['ultimaSecuencia'], 2)

    def test_db06_caida_responde_503(self):
        with mock.patch.object(self.almacen, 'buscar', side_effect=ErrorConexion('caída')):
            respuesta = self.client.get('/auditoria/eventos', **OFICIAL)
        self.assertEqual(respuesta.status_code, 503)
        self.assertEqual(respuesta.json()['error'], 'AUDITORIA_NO_DISPONIBLE')


class VistaVaciaTests(SimpleTestCase):
    def test_sin_registros(self):
        with mock.patch('auditoria.views.almacen', return_value=AlmacenMemoria()):
            eventos = self.client.get('/auditoria/eventos', **OFICIAL).json()
            verificacion = self.client.get('/auditoria/cadena/verificacion', **OFICIAL).json()
        self.assertEqual(eventos, {'eventos': [], 'siguiente': None,
                                   'datosCompletos': False, 'datoPersonalVisible': 'cedula'})
        self.assertTrue(verificacion['integra'])
        self.assertIsNone(verificacion['ultimaSecuencia'])

    def test_almacen_real_se_arma_desde_settings(self):
        from auditoria import views

        with mock.patch('auditoria.views.AlmacenAuditoria.desde_settings', return_value='almacen') as desde:
            self.assertEqual(views.almacen(), 'almacen')
        desde.assert_called_once()

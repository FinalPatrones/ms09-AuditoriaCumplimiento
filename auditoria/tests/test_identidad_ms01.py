"""Cliente que resuelve la cédula del usuario contra ms01 (S7-06, opción B)."""

import httpx
import respx
from django.test import SimpleTestCase, override_settings

from auditoria.identidad_ms01 import ResolutorCedulas, obtener_cedula, obtener_identidad

MS01 = 'http://ms01-prueba:8080'
ANA = '11111111-1111-4111-8111-111111111111'
RUTA = f'{MS01}/interno/usuarios/{ANA}/datos-broker'

DATOS = {
    'usuarioId': ANA,
    'estado': 'ACTIVO',
    'contacto': {'correo': 'ana@ejemplo.com', 'telefono': '+573000000000'},
    'identidad': {'nombre': 'Ana', 'apellido': 'Pérez', 'tipoDocumento': 'CC',
                  'numeroDocumento': '1012345678', 'paisCiudadania': 'COL'},
}


@override_settings(MS01_URL=MS01, MS01_TIMEOUT_SEGUNDOS=1)
class ObtenerCedulaTests(SimpleTestCase):
    @respx.mock
    def test_devuelve_tipo_y_numero_de_documento(self):
        respx.get(RUTA).mock(return_value=httpx.Response(200, json=DATOS))
        self.assertEqual(obtener_cedula(ANA), {'tipoDocumento': 'CC', 'numeroDocumento': '1012345678'})

    @respx.mock
    def test_404_devuelve_none(self):
        respx.get(RUTA).mock(return_value=httpx.Response(404, json={'detail': 'Usuario no encontrado'}))
        self.assertIsNone(obtener_cedula(ANA))

    @respx.mock
    def test_5xx_devuelve_none_sin_propagar(self):
        respx.get(RUTA).mock(return_value=httpx.Response(503))
        self.assertIsNone(obtener_cedula(ANA))

    @respx.mock
    def test_timeout_o_red_devuelve_none(self):
        respx.get(RUTA).mock(side_effect=httpx.ConnectError('sin red'))
        self.assertIsNone(obtener_cedula(ANA))

    @respx.mock
    def test_sin_numero_de_documento_devuelve_none(self):
        respx.get(RUTA).mock(return_value=httpx.Response(200, json={'identidad': {'tipoDocumento': 'CC'}}))
        self.assertIsNone(obtener_cedula(ANA))

    @respx.mock
    def test_sin_tipo_documento_solo_devuelve_el_numero(self):
        respx.get(RUTA).mock(return_value=httpx.Response(200, json={'identidad': {'numeroDocumento': '999'}}))
        self.assertEqual(obtener_cedula(ANA), {'numeroDocumento': '999'})

    def test_id_no_uuid_no_llama_a_ms01(self):
        # Sin respx activo: si intentara llamar, fallaría. Debe cortar antes por el id inválido.
        self.assertIsNone(obtener_cedula('no-es-uuid'))
        self.assertIsNone(obtener_cedula(''))


@override_settings(MS01_URL=MS01, MS01_TIMEOUT_SEGUNDOS=1)
class ObtenerIdentidadTests(SimpleTestCase):
    @respx.mock
    def test_devuelve_cedula_y_nombre_completo(self):
        respx.get(RUTA).mock(return_value=httpx.Response(200, json=DATOS))
        self.assertEqual(obtener_identidad(ANA), {
            'tipoDocumento': 'CC', 'numeroDocumento': '1012345678', 'nombre': 'Ana Pérez'})

    @respx.mock
    def test_la_cedula_nunca_trae_el_nombre(self):
        respx.get(RUTA).mock(return_value=httpx.Response(200, json=DATOS))
        self.assertNotIn('nombre', obtener_cedula(ANA))

    @respx.mock
    def test_solo_nombre_sin_apellido_ni_cedula(self):
        respx.get(RUTA).mock(return_value=httpx.Response(200, json={'identidad': {'nombre': ' Ana '}}))
        self.assertEqual(obtener_identidad(ANA), {'nombre': 'Ana'})
        self.assertIsNone(obtener_cedula(ANA))

    @respx.mock
    def test_sin_datos_devuelve_none(self):
        respx.get(RUTA).mock(return_value=httpx.Response(200, json={'identidad': {}}))
        self.assertIsNone(obtener_identidad(ANA))

    @respx.mock
    def test_fallo_de_ms01_devuelve_none(self):
        respx.get(RUTA).mock(return_value=httpx.Response(503))
        self.assertIsNone(obtener_identidad(ANA))


@override_settings(MS01_URL=MS01, MS01_TIMEOUT_SEGUNDOS=1)
class ResolutorCedulasTests(SimpleTestCase):
    @respx.mock
    def test_cachea_por_usuario_y_no_repite_llamadas(self):
        ruta = respx.get(RUTA).mock(return_value=httpx.Response(200, json=DATOS))
        with ResolutorCedulas() as cedulas:
            a = cedulas.cedula(ANA)
            b = cedulas.cedula(ANA)
            c = cedulas.cedula(ANA)
        self.assertEqual(a, b)
        self.assertEqual(b, c)
        self.assertEqual(ruta.call_count, 1)  # una sola llamada para el mismo usuario

    @respx.mock
    def test_cachea_tambien_el_none(self):
        ruta = respx.get(RUTA).mock(return_value=httpx.Response(404))
        with ResolutorCedulas() as cedulas:
            self.assertIsNone(cedulas.cedula(ANA))
            self.assertIsNone(cedulas.cedula(ANA))
        self.assertEqual(ruta.call_count, 1)

    def test_usuario_vacio_devuelve_none(self):
        with ResolutorCedulas() as cedulas:
            self.assertIsNone(cedulas.cedula(None))
            self.assertIsNone(cedulas.cedula(''))

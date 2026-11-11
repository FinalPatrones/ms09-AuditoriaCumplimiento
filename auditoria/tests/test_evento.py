import json
from datetime import UTC, datetime

from django.test import SimpleTestCase

from auditoria.evento import EventoInvalido, leer_evento

from .apoyo import cuerpo, sobre


class LeerEventoTests(SimpleTestCase):
    def test_evento_plano(self):
        original = sobre('OrdenCreada', usuarioId='u-1', ordenId='o-1', ticker='AAPL', cantidad=3)
        evento = leer_evento(cuerpo(original))
        self.assertEqual(evento.tipo, 'OrdenCreada')
        contenido = evento.contenido(datetime(2026, 11, 10, 16, 0, tzinfo=UTC))
        self.assertEqual(contenido['usuarioId'], 'u-1')
        self.assertEqual(contenido['ordenId'], 'o-1')
        self.assertEqual(contenido['ticker'], 'AAPL')
        self.assertEqual(contenido['productor'], 'ms04')
        self.assertEqual(contenido['version'], 1)
        self.assertEqual(contenido['ocurridoEn'], '2026-11-10T15:00:00.000000Z')
        self.assertEqual(contenido['registradoEn'], '2026-11-10T16:00:00.000000Z')
        # El evento se guarda tal como llegó.
        self.assertEqual(contenido['evento'], original)

    def test_formato_viejo_con_datos_anidados(self):
        original = sobre('OrdenEjecutada')
        original['datos'] = {'usuarioId': 7, 'ordenId': 'o-9'}
        contenido = leer_evento(cuerpo(original)).contenido(datetime.now(UTC))
        self.assertEqual(contenido['usuarioId'], '7')
        self.assertEqual(contenido['ordenId'], 'o-9')
        self.assertNotIn('ticker', contenido)

    def test_omite_campos_que_no_sirven_para_buscar(self):
        original = sobre('X', usuarioId=True, ordenId='', productor='')
        original['version'] = True
        contenido = leer_evento(cuerpo(original)).contenido(datetime.now(UTC))
        for campo in ('usuarioId', 'ordenId', 'productor', 'version'):
            self.assertNotIn(campo, contenido)

    def test_indice_mensual_por_la_fecha_del_evento_en_utc(self):
        original = sobre('OrdenCreada')
        original['ocurridoEn'] = '2026-11-30T21:30:00-05:00'
        self.assertEqual(leer_evento(cuerpo(original)).indice('auditoria'), 'auditoria-2026.12')

    def test_acepta_z_como_utc(self):
        original = sobre('OrdenCreada')
        original['ocurridoEn'] = '2026-01-05T10:00:00.123Z'
        self.assertEqual(leer_evento(cuerpo(original)).indice('auditoria'), 'auditoria-2026.01')

    def test_rechaza_sobres_invalidos(self):
        casos = {
            'no JSON': b'{no es json',
            'lista': b'[]',
            'eventId': cuerpo({**sobre('X'), 'eventId': 'no-uuid'}),
            'tipo': cuerpo({**sobre('X'), 'tipo': ''}),
            'sin fecha': cuerpo({k: v for k, v in sobre('X').items() if k != 'ocurridoEn'}),
            'fecha mala': cuerpo({**sobre('X'), 'ocurridoEn': 'ayer'}),
            'sin zona': cuerpo({**sobre('X'), 'ocurridoEn': '2026-11-10T10:00:00'}),
            'NaN': json.dumps(sobre('X'))[:-1].encode() + b', "monto": NaN}',
        }
        for nombre, crudo in casos.items():
            with self.subTest(nombre), self.assertRaises(EventoInvalido):
                leer_evento(crudo)

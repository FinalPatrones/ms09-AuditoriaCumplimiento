"""Pruebas unitarias del encadenamiento por hash (S5-03)."""

import hashlib
import json

from django.test import SimpleTestCase

from auditoria import cadena
from auditoria.cadena import GENESIS, Cabeza, calcular_hash, encadenar, verificar


def armar(n):
    registros, cabeza = [], None
    for i in range(1, n + 1):
        registro = encadenar({'eventId': f'e{i}', 'tipo': 'OrdenCreada', 'evento': {'monto': '10.50', 'n': i}}, cabeza)
        registros.append(registro)
        cabeza = Cabeza(registro['secuencia'], registro['hash'])
    return registros


class EncadenarTests(SimpleTestCase):
    def test_el_primer_registro_cuelga_del_genesis(self):
        registro = encadenar({'eventId': 'e1'}, None)
        self.assertEqual(registro['secuencia'], 1)
        self.assertEqual(registro['hashAnterior'], GENESIS)

    def test_cada_registro_guarda_el_hash_del_anterior(self):
        r1, r2, r3 = armar(3)
        self.assertEqual(r2['hashAnterior'], r1['hash'])
        self.assertEqual(r3['hashAnterior'], r2['hash'])
        self.assertEqual([r['secuencia'] for r in (r1, r2, r3)], [1, 2, 3])

    def test_formula_del_hash(self):
        # La fórmula escrita a mano, para revisarla contra cadena.py.
        registro = encadenar({'tipo': 'OrdenCreada', 'eventId': 'e1', 'evento': {'b': 1, 'a': 'ñ'}}, None)
        contenido = {'eventId': 'e1', 'evento': {'a': 'ñ', 'b': 1}, 'secuencia': 1, 'tipo': 'OrdenCreada'}
        esperado = hashlib.sha256(
            json.dumps(contenido, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
            + GENESIS.encode('ascii')
        ).hexdigest()
        self.assertEqual(registro['hash'], esperado)

    def test_el_hash_no_depende_del_orden_de_las_claves(self):
        a = encadenar({'x': 1, 'y': {'p': 1, 'q': 2}}, None)
        b = encadenar({'y': {'q': 2, 'p': 1}, 'x': 1}, None)
        self.assertEqual(a['hash'], b['hash'])

    def test_ignora_hashes_que_vengan_en_el_contenido(self):
        registro = encadenar({'eventId': 'e1', 'hash': 'falso', 'hashAnterior': 'falso'}, None)
        self.assertEqual(registro['hashAnterior'], GENESIS)
        self.assertEqual(registro['hash'], calcular_hash(registro))

    def test_cambia_el_hash_si_cambia_el_anterior(self):
        a = encadenar({'eventId': 'e2'}, Cabeza(1, 'a' * 64))
        b = encadenar({'eventId': 'e2'}, Cabeza(1, 'b' * 64))
        self.assertNotEqual(a['hash'], b['hash'])


class VerificarTests(SimpleTestCase):
    def test_cadena_vacia_es_integra(self):
        resultado = verificar([])
        self.assertTrue(resultado.integra)
        self.assertEqual(resultado.revisados, 0)
        self.assertIsNone(resultado.ultima)

    def test_cadena_intacta(self):
        registros = armar(4)
        resultado = verificar(registros)
        self.assertTrue(resultado.integra)
        self.assertEqual(resultado.revisados, 4)
        self.assertEqual(resultado.ultima, Cabeza(4, registros[-1]['hash']))

    def test_editar_un_registro_se_detecta_en_ese_registro(self):
        registros = armar(4)
        registros[1]['evento']['monto'] = '99999.00'
        resultado = verificar(registros)
        self.assertFalse(resultado.integra)
        self.assertEqual(resultado.ruptura.secuencia, 2)
        self.assertEqual(resultado.ruptura.event_id, 'e2')
        self.assertEqual(resultado.ruptura.motivo, cadena.HASH_ALTERADO)
        self.assertEqual(resultado.ultima.secuencia, 1)

    def test_editar_y_recalcular_el_hash_rompe_el_enlace_siguiente(self):
        registros = armar(4)
        registros[1]['tipo'] = 'OrdenCancelada'
        registros[1]['hash'] = calcular_hash(registros[1])
        resultado = verificar(registros)
        self.assertEqual(resultado.ruptura.secuencia, 3)
        self.assertEqual(resultado.ruptura.motivo, cadena.ENLACE_ROTO)

    def test_borrar_un_registro_deja_un_hueco(self):
        registros = armar(4)
        del registros[2]
        resultado = verificar(registros)
        self.assertEqual(resultado.ruptura.secuencia, 4)
        self.assertEqual(resultado.ruptura.motivo, cadena.SECUENCIA_FALTANTE)

    def test_secuencia_repetida(self):
        registros = armar(3)
        registros.insert(2, dict(registros[1]))
        resultado = verificar(registros)
        self.assertEqual(resultado.ruptura.motivo, cadena.SECUENCIA_REPETIDA)

    def test_registro_sin_campos_de_cadena(self):
        registros = armar(2)
        del registros[1]['hash']
        resultado = verificar(registros)
        self.assertEqual(resultado.ruptura.motivo, cadena.REGISTRO_INVALIDO)
        self.assertEqual(resultado.ruptura.secuencia, 2)

    def test_secuencia_que_no_es_entero(self):
        registros = armar(1)
        registros[0]['secuencia'] = '1'
        resultado = verificar(registros)
        self.assertEqual(resultado.ruptura.motivo, cadena.REGISTRO_INVALIDO)
        self.assertIsNone(resultado.ruptura.secuencia)

    def test_contenido_que_no_se_puede_serializar(self):
        registros = armar(1)
        registros[0]['evento'] = {'monto': float('nan')}
        resultado = verificar(registros)
        self.assertEqual(resultado.ruptura.motivo, cadena.REGISTRO_INVALIDO)

    def test_insertar_un_registro_falso_al_inicio(self):
        registros = armar(2)
        falso = encadenar({'eventId': 'falso'}, Cabeza(0, 'f' * 64))
        resultado = verificar([falso, *registros[1:]])
        self.assertEqual(resultado.ruptura.motivo, cadena.ENLACE_ROTO)
        self.assertEqual(resultado.ruptura.secuencia, 1)

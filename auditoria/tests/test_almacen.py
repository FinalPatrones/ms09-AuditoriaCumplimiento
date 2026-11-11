"""AlmacenAuditoria contra un cliente de Elasticsearch simulado (forma de las llamadas)."""

from unittest import mock

from django.test import SimpleTestCase, override_settings
from elasticsearch import ConflictError

from auditoria import almacen as modulo
from auditoria.almacen import MAPEO, AlmacenAuditoria


def respuesta(*fuentes, con_sort=False):
    hits = []
    for fuente in fuentes:
        hit = {'_source': fuente}
        if con_sort:
            hit['sort'] = [fuente['secuencia']]
        hits.append(hit)
    return {'hits': {'hits': hits}}


class AlmacenTests(SimpleTestCase):
    def setUp(self):
        self.cliente = mock.Mock()
        self.almacen = AlmacenAuditoria(self.cliente, 'auditoria')

    def test_preparar_instala_el_mapeo_estricto_antes_de_cargar_datos(self):
        self.almacen.preparar()
        argumentos = self.cliente.indices.put_index_template.call_args.kwargs
        self.assertEqual(argumentos['index_patterns'], ['auditoria-*'])
        self.assertEqual(argumentos['template']['mappings'], MAPEO)
        self.assertEqual(MAPEO['dynamic'], 'strict')
        self.assertFalse(MAPEO['properties']['evento']['enabled'])
        self.assertEqual(argumentos['template']['settings']['number_of_replicas'], 0)

    def test_crear_usa_create_para_no_sobrescribir(self):
        self.assertTrue(self.almacen.crear('auditoria-2026.11', 'id-1', {'secuencia': 1}))
        self.cliente.create.assert_called_once_with(index='auditoria-2026.11', id='id-1', document={'secuencia': 1})
        self.cliente.update.assert_not_called()
        self.cliente.index.assert_not_called()

    def test_crear_devuelve_false_si_el_id_ya_existe(self):
        self.cliente.create.side_effect = ConflictError('existe', mock.Mock(status=409), {})
        self.assertFalse(self.almacen.crear('auditoria-2026.11', 'id-1', {}))

    def test_ultimo(self):
        self.cliente.search.return_value = respuesta({'secuencia': 9, 'hash': 'h'})
        self.assertEqual(self.almacen.ultimo(), {'secuencia': 9, 'hash': 'h'})
        self.cliente.indices.refresh.assert_called_once()
        self.assertEqual(self.cliente.search.call_args.kwargs['sort'], [{'secuencia': 'desc'}])

    def test_ultimo_sin_registros(self):
        self.cliente.search.return_value = respuesta()
        self.assertIsNone(self.almacen.ultimo())

    def test_recorrer_pagina_con_search_after(self):
        self.cliente.search.side_effect = [
            respuesta({'secuencia': 1}, {'secuencia': 2}, con_sort=True),
            respuesta({'secuencia': 3}, con_sort=True),
        ]
        with mock.patch.object(modulo, 'LOTE_RECORRIDO', 2):
            secuencias = [r['secuencia'] for r in self.almacen.recorrer()]
        self.assertEqual(secuencias, [1, 2, 3])
        primera, segunda = self.cliente.search.call_args_list
        self.assertNotIn('search_after', primera.kwargs)
        self.assertEqual(segunda.kwargs['search_after'], [2])
        self.assertEqual(primera.kwargs['sort'], [{'secuencia': 'asc'}])

    def test_recientes(self):
        self.cliente.search.return_value = respuesta({'secuencia': 5})
        self.assertEqual(self.almacen.recientes(10), [{'secuencia': 5}])
        self.assertEqual(self.cliente.search.call_args.kwargs['query'], {'match_all': {}})
        self.almacen.recientes(10, antes=5)
        self.assertEqual(self.cliente.search.call_args.kwargs['query'], {'range': {'secuencia': {'lt': 5}}})

    @override_settings(ELASTICSEARCH_URL='http://db06:9200', ELASTICSEARCH_USUARIO='ms09', ELASTICSEARCH_CLAVE='x',
                       AUDITORIA_PREFIJO_INDICE='auditoria')
    def test_desde_settings_con_usuario(self):
        with mock.patch.object(modulo, 'Elasticsearch') as clase:
            almacen = AlmacenAuditoria.desde_settings()
        self.assertEqual(clase.call_args.args, ('http://db06:9200',))
        self.assertEqual(clase.call_args.kwargs['basic_auth'], ('ms09', 'x'))
        self.assertEqual(almacen.patron, 'auditoria-*')

    @override_settings(ELASTICSEARCH_USUARIO='')
    def test_desde_settings_sin_usuario(self):
        with mock.patch.object(modulo, 'Elasticsearch') as clase:
            AlmacenAuditoria.desde_settings()
        self.assertIsNone(clase.call_args.kwargs['basic_auth'])

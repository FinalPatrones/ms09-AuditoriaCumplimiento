"""Integración contra un Elasticsearch de verdad (se salta si no hay uno).

    docker run -d --rm --name es-ms09 -p 127.0.0.1:9201:9200 -e discovery.type=single-node \\
      -e xpack.security.enabled=false -e ES_JAVA_OPTS="-Xms256m -Xmx256m" \\
      docker.elastic.co/elasticsearch/elasticsearch:9.5.5
    ELASTICSEARCH_URL_PRUEBAS=http://localhost:9201 python manage.py test auditoria.tests.test_elasticsearch_real

Usa un prefijo de índice propio y lo borra al terminar. Edita un documento con
``index`` (lo que haría alguien con permisos de superusuario) y comprueba que la
verificación lo detecta.
"""

import os
import unittest
import uuid
from datetime import datetime

from django.test import SimpleTestCase
from elasticsearch import Elasticsearch

from auditoria import cadena
from auditoria.almacen import AlmacenAuditoria, FiltroAuditoria
from auditoria.cadena import verificar
from auditoria.consumidor import Consumidor
from auditoria.registro import Registrador

from .apoyo import CanalFalso, Metodo, cuerpo, sobre

URL = os.environ.get('ELASTICSEARCH_URL_PRUEBAS', '')


@unittest.skipUnless(URL, 'Sin ELASTICSEARCH_URL_PRUEBAS: se salta la integración con Elasticsearch')
class ElasticsearchRealTests(SimpleTestCase):
    def setUp(self):
        self.cliente = Elasticsearch(URL)
        self.prefijo = f'prueba-ms09-{uuid.uuid4().hex[:8]}'
        self.almacen = AlmacenAuditoria(self.cliente, self.prefijo)
        self.almacen.preparar()
        self.addCleanup(self.limpiar)
        self.consumidor = Consumidor(Registrador(self.almacen), espera_error=0)
        self.eventos = [sobre(t, minutos=i, ordenId='o-1') for i, t in
                        enumerate(['OrdenCreada', 'OrdenLista', 'OrdenEjecutada', 'SaldoActualizado'])]

    def limpiar(self):
        # Elasticsearch 9 no borra con comodines (action.destructive_requires_name): por nombre.
        indices = self.cliente.indices.get(index=f'{self.prefijo}-*', ignore_unavailable=True, allow_no_indices=True)
        for indice in indices.body:
            self.cliente.indices.delete(index=indice)
        self.cliente.indices.delete_index_template(name=f'{self.prefijo}-plantilla')

    def entregar(self, eventos, consumidor=None):
        for i, evento in enumerate(eventos):
            (consumidor or self.consumidor).procesar(CanalFalso(), Metodo(i), None, cuerpo(evento))

    def test_flujo_reproceso_y_alteracion(self):
        self.entregar(self.eventos)
        # Reprocesar con otro consumidor (como tras un reinicio) no duplica.
        self.entregar(self.eventos, Consumidor(Registrador(self.almacen), espera_error=0))
        registros = list(self.almacen.recorrer())
        self.assertEqual([r['tipo'] for r in registros], ['OrdenCreada', 'OrdenLista', 'OrdenEjecutada',
                                                          'SaldoActualizado'])
        self.assertTrue(verificar(registros).integra)

        mapeo = self.cliente.indices.get_mapping(index=f'{self.prefijo}-*')
        self.assertEqual(next(iter(mapeo.body.values()))['mappings']['dynamic'], 'strict')

        alterado = registros[1]
        alterado['evento']['cantidad'] = 999
        indice = f'{self.prefijo}-2026.11'
        self.cliente.index(index=indice, id=alterado['eventId'], document=alterado, refresh=True)
        resultado = verificar(self.almacen.recorrer())
        self.assertFalse(resultado.integra)
        self.assertEqual(resultado.ruptura.secuencia, 2)
        self.assertEqual(resultado.ruptura.motivo, cadena.HASH_ALTERADO)

    def test_filtros_estado_y_traza_con_runtime_fields(self):
        """Los filtros por estado y mercado leen ``evento`` (sin indexar) con runtime fields."""
        orden, otra = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
        self.entregar([
            sobre('MercadoCerrado', minutos=0, productor='ms02', mercadoCodigo='NASDAQ'),
            sobre('OrdenCreada', minutos=1, ordenId=orden, usuarioId='u-1', ticker='AAPL', mercadoCodigo='NASDAQ'),
            sobre('OrdenEstadoCambiado', minutos=1, ordenId=orden, usuarioId='u-1', estadoNuevo='PENDIENTE'),
            sobre('MercadoAbierto', minutos=2, productor='ms02', mercadoCodigo='nasdaq'),
            sobre('MercadoAbierto', minutos=2, productor='ms02', mercadoCodigo='NYSE'),
            sobre('OrdenEjecutada', minutos=3, productor='ms05', ordenId=orden, usuarioId='u-1', ticker='AAPL'),
            sobre('OrdenCancelada', minutos=4, ordenId=otra, usuarioId='u-2', ticker='MSFT', motivo='VENCIMIENTO'),
        ])
        self.cliente.indices.refresh(index=f'{self.prefijo}-*')

        def secuencias(filtro, limite=50, antes=None):
            return [r['secuencia'] for r in self.almacen.buscar(filtro, limite, antes)]

        self.assertEqual(secuencias(FiltroAuditoria(estado='PENDIENTE')), [3, 2])
        self.assertEqual(secuencias(FiltroAuditoria(estado='EXPIRADA')), [7])
        self.assertEqual(secuencias(FiltroAuditoria(estado='EJECUTADA', usuario_id='u-1')), [6])
        self.assertEqual(secuencias(FiltroAuditoria(ticker='AAPL', tipos=('OrdenCreada', 'OrdenEjecutada'))), [6, 2])
        self.assertEqual(secuencias(FiltroAuditoria(), limite=2, antes=5), [4, 3])
        self.assertEqual([r['secuencia'] for r in self.almacen.de_orden(orden)], [2, 3, 6])

        desde, hasta = (datetime.fromisoformat(r['ocurridoEn']) for r in (self.almacen.de_orden(orden)[0],
                                                                          self.almacen.de_orden(orden)[-1]))
        mercado = self.almacen.de_mercado('NASDAQ', desde, hasta)
        self.assertEqual([(r['tipo'], r['secuencia']) for r in mercado], [('MercadoAbierto', 4)])

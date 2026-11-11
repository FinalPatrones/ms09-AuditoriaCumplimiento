"""Consumidor y prueba de integración con eventos simulados de un flujo de compra."""

import uuid
from unittest import mock

from django.test import SimpleTestCase
from elasticsearch import BadRequestError

from auditoria import cadena
from auditoria.cadena import verificar
from auditoria.consumidor import Consumidor
from auditoria.registro import Registrador

from .apoyo import AlmacenMemoria, CanalFalso, Metodo, cuerpo, sobre


class ConsumidorTests(SimpleTestCase):
    def setUp(self):
        self.almacen = AlmacenMemoria()
        self.consumidor = Consumidor(Registrador(self.almacen), espera_error=0)
        self.canal = CanalFalso()

    def entregar(self, crudo, etiqueta=1):
        self.consumidor.procesar(self.canal, Metodo(etiqueta), None, crudo)

    def test_ack_despues_de_registrar(self):
        self.entregar(cuerpo(sobre('OrdenCreada')))
        self.assertEqual(self.canal.acks, [1])
        self.assertEqual(len(list(self.almacen.recorrer())), 1)

    def test_sobre_invalido_va_a_la_dlq(self):
        self.entregar(b'no es json', etiqueta=7)
        self.assertEqual(self.canal.nacks, [(7, False)])
        self.assertEqual(self.canal.acks, [])

    def test_rechazo_de_elasticsearch_va_a_la_dlq(self):
        self.almacen.fallo_crear = BadRequestError('mapeo', mock.Mock(status=400), {})
        self.entregar(cuerpo(sobre('OrdenCreada')), etiqueta=3)
        self.assertEqual(self.canal.nacks, [(3, False)])

    def test_db06_caida_reencola(self):
        self.almacen.fallo_crear = ConnectionError('db06 caída')
        self.entregar(cuerpo(sobre('OrdenCreada')), etiqueta=4)
        self.assertEqual(self.canal.nacks, [(4, True)])
        self.assertEqual(list(self.almacen.recorrer()), [])

    def test_duplicado_hace_ack_sin_escribir(self):
        evento = sobre('OrdenCreada')
        self.entregar(cuerpo(evento), etiqueta=1)
        self.entregar(cuerpo(evento), etiqueta=2)
        self.assertEqual(self.canal.acks, [1, 2])
        self.assertEqual(len(list(self.almacen.recorrer())), 1)


class FlujoDeCompraTests(SimpleTestCase):
    """Criterio de terminado de S5-03 con eventos simulados de una compra completa."""

    FLUJO = [
        ('OrdenCreada', 'ms04'),
        ('OrdenEstadoCambiado', 'ms04'),
        ('OrdenLista', 'ms04'),
        ('OrdenEjecutada', 'ms05'),
        ('SaldoActualizado', 'ms06'),
        ('ComisionLiquidada', 'ms06'),
        ('PortafolioActualizado', 'ms06'),
        ('OrdenEstadoCambiado', 'ms04'),
    ]

    def setUp(self):
        self.almacen = AlmacenMemoria()
        self.consumidor = Consumidor(Registrador(self.almacen), espera_error=0)
        self.canal = CanalFalso()
        self.orden = str(uuid.uuid4())
        self.usuario = str(uuid.uuid4())
        self.eventos = [
            sobre(tipo, minutos=i, productor=productor, ordenId=self.orden, usuarioId=self.usuario, ticker='AAPL')
            for i, (tipo, productor) in enumerate(self.FLUJO)
        ]

    def entregar_todo(self, eventos):
        for i, evento in enumerate(eventos):
            self.consumidor.procesar(self.canal, Metodo(i), None, cuerpo(evento))

    def test_todos_los_eventos_aparecen_en_orden(self):
        self.entregar_todo(self.eventos)
        registros = list(self.almacen.recorrer())
        self.assertEqual([r['tipo'] for r in registros], [tipo for tipo, _ in self.FLUJO])
        self.assertEqual([r['eventId'] for r in registros], [e['eventId'] for e in self.eventos])
        self.assertTrue(all(r['ordenId'] == self.orden for r in registros))
        self.assertTrue(verificar(registros).integra)

    def test_reprocesar_el_flujo_no_duplica(self):
        self.entregar_todo(self.eventos)
        self.entregar_todo(self.eventos)  # RabbitMQ entrega "al menos una vez".
        registros = list(self.almacen.recorrer())
        self.assertEqual(len(registros), len(self.FLUJO))
        self.assertTrue(verificar(registros).integra)

    def test_alterar_un_registro_a_mano_rompe_la_verificacion(self):
        self.entregar_todo(self.eventos)

        def cambiar_cantidad(doc):
            doc['evento']['cantidad'] = 1000

        self.almacen.alterar(4, cambiar_cantidad)
        resultado = verificar(self.almacen.recorrer())
        self.assertFalse(resultado.integra)
        self.assertEqual(resultado.ruptura.secuencia, 4)
        self.assertEqual(resultado.ruptura.motivo, cadena.HASH_ALTERADO)

    def test_borrar_un_registro_a_mano_rompe_la_verificacion(self):
        self.entregar_todo(self.eventos)
        self.almacen.borrar(5)
        resultado = verificar(self.almacen.recorrer())
        self.assertEqual(resultado.ruptura.motivo, cadena.SECUENCIA_FALTANTE)
        self.assertEqual(resultado.ruptura.secuencia, 6)

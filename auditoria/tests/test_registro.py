from datetime import UTC, datetime

from django.test import SimpleTestCase

from auditoria.cadena import GENESIS, verificar
from auditoria.evento import leer_evento
from auditoria.registro import Registrador

from .apoyo import AlmacenMemoria, cuerpo, sobre


def evento(tipo, **kwargs):
    return leer_evento(cuerpo(sobre(tipo, **kwargs)))


class RegistradorTests(SimpleTestCase):
    def setUp(self):
        self.almacen = AlmacenMemoria()
        self.registrador = Registrador(self.almacen, reloj=lambda: datetime(2026, 11, 10, tzinfo=UTC))

    def test_registra_y_encadena(self):
        self.assertTrue(self.registrador.registrar(evento('OrdenCreada')))
        self.assertTrue(self.registrador.registrar(evento('OrdenEjecutada')))
        r1, r2 = self.almacen.recorrer()
        self.assertEqual(r1['hashAnterior'], GENESIS)
        self.assertEqual(r2['hashAnterior'], r1['hash'])
        self.assertTrue(verificar(self.almacen.recorrer()).integra)

    def test_guarda_en_el_indice_del_mes_con_el_event_id_como_id(self):
        e = evento('OrdenCreada')
        self.registrador.registrar(e)
        self.assertIn(e.event_id, self.almacen.indices['auditoria-2026.11'])

    def test_reprocesar_no_duplica(self):
        e = evento('OrdenCreada')
        self.assertTrue(self.registrador.registrar(e))
        self.assertFalse(self.registrador.registrar(e))
        self.assertTrue(self.registrador.registrar(evento('OrdenEjecutada')))
        registros = list(self.almacen.recorrer())
        self.assertEqual([r['secuencia'] for r in registros], [1, 2])
        self.assertTrue(verificar(registros).integra)

    def test_al_reiniciar_continua_la_cadena_desde_db06(self):
        self.registrador.registrar(evento('OrdenCreada'))
        otro = Registrador(self.almacen)
        otro.registrar(evento('OrdenEjecutada'))
        self.assertEqual([r['secuencia'] for r in self.almacen.recorrer()], [1, 2])
        self.assertTrue(verificar(self.almacen.recorrer()).integra)

    def test_timeout_con_documento_guardado_no_bifurca_la_cadena(self):
        self.registrador.registrar(evento('OrdenCreada'))
        e = evento('OrdenEjecutada')
        self.almacen.fallo_crear = TimeoutError('sin respuesta')
        self.almacen.escribir_antes_de_fallar = True
        with self.assertRaises(TimeoutError):
            self.registrador.registrar(e)
        # El reintento del mismo evento choca con su _id y el siguiente sigue la cadena real.
        self.assertFalse(self.registrador.registrar(e))
        self.registrador.registrar(evento('SaldoActualizado', productor='ms06'))
        registros = list(self.almacen.recorrer())
        self.assertEqual([r['secuencia'] for r in registros], [1, 2, 3])
        self.assertTrue(verificar(registros).integra)

    def test_error_sin_escribir_reintenta_con_la_misma_secuencia(self):
        e = evento('OrdenCreada')
        self.almacen.fallo_crear = ConnectionError('db06 caída')
        with self.assertRaises(ConnectionError):
            self.registrador.registrar(e)
        self.assertTrue(self.registrador.registrar(e))
        self.assertEqual([r['secuencia'] for r in self.almacen.recorrer()], [1])

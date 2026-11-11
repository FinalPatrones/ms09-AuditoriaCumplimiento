"""Registro de un evento al final de la cadena.

Un solo escritor: el consumidor ``consumir_eventos`` (un contenedor, prefetch 1). Por
eso la cabeza de la cadena se guarda en memoria y solo se relee de Elasticsearch al
arrancar o cuando algo sale raro:

- Error al escribir (timeout, red): el documento pudo quedar guardado aunque no llegó
  la respuesta. Se olvida la cabeza; el próximo evento la relee y el reintento de este
  choca con su propio ``_id`` (duplicado), así la cadena no se bifurca.
- Duplicado (409): el evento ya estaba; no se escribe nada y se relee la cabeza por
  si la de memoria quedó atrás.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from .almacen import AlmacenAuditoria
from .cadena import Cabeza, encadenar
from .evento import Evento

log = logging.getLogger(__name__)


def _ahora() -> datetime:
    return datetime.now(UTC)


class Registrador:
    def __init__(self, almacen: AlmacenAuditoria, reloj: Callable[[], datetime] = _ahora):
        self.almacen = almacen
        self.reloj = reloj
        self._cabeza: Cabeza | None = None
        self._cabeza_conocida = False

    def cabeza(self) -> Cabeza | None:
        if not self._cabeza_conocida:
            ultimo = self.almacen.ultimo()
            self._cabeza = Cabeza(ultimo['secuencia'], ultimo['hash']) if ultimo else None
            self._cabeza_conocida = True
        return self._cabeza

    def olvidar_cabeza(self) -> None:
        self._cabeza_conocida = False

    def registrar(self, evento: Evento) -> bool:
        """Agrega el evento a la cadena. ``False`` si ya estaba registrado."""
        registro = encadenar(evento.contenido(self.reloj()), self.cabeza())
        try:
            creado = self.almacen.crear(evento.indice(self.almacen.prefijo), evento.event_id, registro)
        except Exception:
            self.olvidar_cabeza()
            raise
        if not creado:
            log.info('Evento %s (%s) ya registrado; no se duplica', evento.event_id, evento.tipo)
            self.olvidar_cabeza()
            return False
        self._cabeza = Cabeza(registro['secuencia'], registro['hash'])
        return True

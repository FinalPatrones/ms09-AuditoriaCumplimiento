"""Dobles de prueba: almacén en memoria con el mismo contrato que AlmacenAuditoria."""

import json
import uuid
from datetime import UTC, datetime, timedelta

from auditoria.almacen import TIPOS_MERCADO, FiltroAuditoria, mercado_de

INICIO = datetime(2026, 11, 10, 15, 0, tzinfo=UTC)


class AlmacenMemoria:
    """Como Elasticsearch para la cadena: ``create`` choca con un ``_id`` repetido en el
    mismo índice y los documentos vuelven por JSON (como el ``_source``)."""

    def __init__(self, prefijo='auditoria'):
        self.prefijo = prefijo
        self.indices: dict[str, dict[str, str]] = {}
        self.preparado = False
        # Excepción que lanza el próximo crear; con escribir_antes_de_fallar simula un
        # timeout después de que Elasticsearch ya guardó el documento.
        self.fallo_crear: Exception | None = None
        self.escribir_antes_de_fallar = False

    def preparar(self):
        self.preparado = True

    def _todos(self):
        return [json.loads(doc) for docs in self.indices.values() for doc in docs.values()]

    def ultimo(self):
        todos = self._todos()
        return max(todos, key=lambda d: d['secuencia']) if todos else None

    def crear(self, indice, id_documento, documento):
        docs = self.indices.setdefault(indice, {})
        if self.fallo_crear is not None:
            fallo, self.fallo_crear = self.fallo_crear, None
            if self.escribir_antes_de_fallar:
                docs[id_documento] = json.dumps(documento)
            raise fallo
        if id_documento in docs:
            return False
        docs[id_documento] = json.dumps(documento)
        return True

    def recorrer(self):
        yield from sorted(self._todos(), key=lambda d: d['secuencia'])

    def recientes(self, limite, antes=None):
        return self.buscar(FiltroAuditoria(), limite, antes)

    def buscar(self, filtro, limite, antes=None):
        todos = sorted(self._todos(), key=lambda d: d['secuencia'], reverse=True)
        if antes is not None:
            todos = [d for d in todos if d['secuencia'] < antes]
        return [d for d in todos if filtro.admite(d)][:limite]

    def de_orden(self, orden_id):
        return sorted((d for d in self._todos() if d.get('ordenId') == orden_id), key=lambda d: d['secuencia'])

    def de_mercado(self, codigo, desde, hasta):
        return sorted((d for d in self._todos()
                       if d['tipo'] in TIPOS_MERCADO and mercado_de(d) == codigo.upper()
                       and desde <= datetime.fromisoformat(d['ocurridoEn']) <= hasta),
                      key=lambda d: d['secuencia'])

    def alterar(self, secuencia, cambio):
        """Edición "a mano" de un documento, como haría alguien con permisos de superusuario."""
        for docs in self.indices.values():
            for id_documento, crudo in docs.items():
                doc = json.loads(crudo)
                if doc['secuencia'] == secuencia:
                    cambio(doc)
                    docs[id_documento] = json.dumps(doc)
                    return
        raise KeyError(secuencia)

    def borrar(self, secuencia):
        for docs in self.indices.values():
            for id_documento, crudo in list(docs.items()):
                if json.loads(crudo)['secuencia'] == secuencia:
                    del docs[id_documento]
                    return
        raise KeyError(secuencia)


def sobre(tipo, minutos=0, event_id=None, **datos):
    """Evento plano como lo publican los ms#."""
    return {
        'eventId': str(event_id or uuid.uuid4()),
        'tipo': tipo,
        'version': 1,
        'productor': datos.pop('productor', 'ms04'),
        'ocurridoEn': (INICIO + timedelta(minutes=minutos)).isoformat(),
        **datos,
    }


def cuerpo(evento):
    return json.dumps(evento).encode('utf-8')


class Metodo:
    def __init__(self, etiqueta):
        self.delivery_tag = etiqueta


class CanalFalso:
    def __init__(self):
        self.acks = []
        self.nacks = []

    def basic_ack(self, delivery_tag):
        self.acks.append(delivery_tag)

    def basic_nack(self, delivery_tag, requeue):
        self.nacks.append((delivery_tag, requeue))

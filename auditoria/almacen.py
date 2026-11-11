"""Registro de auditoría en db06 Elasticsearch, índices ``auditoria-AAAA.MM``.

Append-only en dos niveles:

1. El código solo crea documentos (``create``: si el ``_id`` ya existe responde 409 y
   no lo toca). No hay update ni delete en ningún lado.
2. El usuario ``ms09`` de Elasticsearch (rol ``bases_datos`` de inf05) solo tiene
   ``create_doc``: aunque el código quisiera, no puede editar ni borrar.

El mapeo vive en una plantilla de índice que se instala antes del primer documento
(``preparar``), con ``dynamic: strict``: un campo inesperado se rechaza en vez de
cambiar el mapeo. El evento original va en ``evento`` sin indexar (``enabled: false``)
para guardarlo idéntico, sin importar qué datos traiga.
"""

from collections.abc import Iterator

from django.conf import settings
from elasticsearch import ConflictError, Elasticsearch

PALABRA = {'type': 'keyword'}
FECHA = {'type': 'date'}

MAPEO = {
    'dynamic': 'strict',
    'properties': {
        'secuencia': {'type': 'long'},
        'eventId': PALABRA,
        'tipo': PALABRA,
        'productor': PALABRA,
        'version': {'type': 'integer'},
        'ocurridoEn': FECHA,
        'registradoEn': FECHA,
        'usuarioId': PALABRA,
        'ordenId': PALABRA,
        'ticker': PALABRA,
        'evento': {'type': 'object', 'enabled': False},
        'hashAnterior': PALABRA,
        'hash': PALABRA,
    },
}

# Un nodo (db06): sin réplicas, o el índice queda en amarillo para siempre.
AJUSTES = {'number_of_shards': 1, 'number_of_replicas': 0}

LOTE_RECORRIDO = 1000


class AlmacenAuditoria:
    def __init__(self, cliente: Elasticsearch, prefijo: str):
        self.cliente = cliente
        self.prefijo = prefijo
        self.patron = f'{prefijo}-*'

    @classmethod
    def desde_settings(cls) -> 'AlmacenAuditoria':
        usuario = settings.ELASTICSEARCH_USUARIO
        cliente = Elasticsearch(
            settings.ELASTICSEARCH_URL,
            basic_auth=(usuario, settings.ELASTICSEARCH_CLAVE) if usuario else None,
            request_timeout=settings.ELASTICSEARCH_TIMEOUT_SEGUNDOS,
            retry_on_timeout=False,
        )
        return cls(cliente, settings.AUDITORIA_PREFIJO_INDICE)

    def preparar(self) -> None:
        """Instala (o actualiza) la plantilla con el mapeo. Idempotente."""
        self.cliente.indices.put_index_template(
            name=f'{self.prefijo}-plantilla',
            index_patterns=[self.patron],
            priority=200,
            template={'settings': AJUSTES, 'mappings': MAPEO},
            meta={'servicio': 'ms09', 'descripcion': 'Registro append-only encadenado por hash (S5-03)'},
        )

    def ultimo(self) -> dict | None:
        """Último registro de la cadena (mayor secuencia), visto después de un refresh."""
        self.cliente.indices.refresh(index=self.patron, ignore_unavailable=True, allow_no_indices=True)
        respuesta = self.cliente.search(
            index=self.patron,
            size=1,
            sort=[{'secuencia': 'desc'}],
            ignore_unavailable=True,
            allow_no_indices=True,
        )
        hits = respuesta['hits']['hits']
        return hits[0]['_source'] if hits else None

    def crear(self, indice: str, id_documento: str, documento: dict) -> bool:
        """Crea el documento. ``False`` si ese ``_id`` ya estaba (evento repetido)."""
        try:
            self.cliente.create(index=indice, id=id_documento, document=documento)
        except ConflictError:
            return False
        return True

    def recorrer(self) -> Iterator[dict]:
        """Todos los registros por secuencia ascendente (para verificar la cadena)."""
        self.cliente.indices.refresh(index=self.patron, ignore_unavailable=True, allow_no_indices=True)
        despues = None
        while True:
            extra = {'search_after': despues} if despues is not None else {}
            respuesta = self.cliente.search(
                index=self.patron,
                size=LOTE_RECORRIDO,
                sort=[{'secuencia': 'asc'}],
                track_total_hits=False,
                ignore_unavailable=True,
                allow_no_indices=True,
                **extra,
            )
            hits = respuesta['hits']['hits']
            yield from (hit['_source'] for hit in hits)
            if len(hits) < LOTE_RECORRIDO:
                return
            despues = hits[-1]['sort']

    def recientes(self, limite: int, antes: int | None = None) -> list[dict]:
        """Los ``limite`` registros más recientes, o los anteriores a la secuencia ``antes``."""
        consulta = {'range': {'secuencia': {'lt': antes}}} if antes is not None else {'match_all': {}}
        respuesta = self.cliente.search(
            index=self.patron,
            size=limite,
            sort=[{'secuencia': 'desc'}],
            query=consulta,
            track_total_hits=False,
            ignore_unavailable=True,
            allow_no_indices=True,
        )
        return [hit['_source'] for hit in respuesta['hits']['hits']]

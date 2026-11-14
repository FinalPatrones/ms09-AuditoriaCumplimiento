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
from dataclasses import dataclass
from datetime import UTC, datetime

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
# Una orden produce pocos eventos (creación, transiciones, ejecuciones parciales...).
MAXIMO_EVENTOS_ORDEN = 500
MAXIMO_EVENTOS_MERCADO = 50

# Estado que deja cada evento de orden que no trae ``estadoNuevo`` (S6-06).
ESTADO_POR_TIPO = {
    'OrdenCreada': 'PENDIENTE',
    'OrdenLista': 'ENVIADA',
    'OrdenEjecucionParcial': 'EN_EJECUCION',
    'OrdenEjecutada': 'EJECUTADA',
    'OrdenRechazada': 'RECHAZADA',
    'OrdenCancelada': 'CANCELADA',
}
TIPOS_MERCADO = ('MercadoAbierto', 'MercadoCerrado', 'HorarioMercadoCambiado')

# ``evento`` se guarda sin indexar (enabled: false): el estado y el mercado se leen del
# _source con runtime fields, sin tocar el mapeo estricto de los índices que ya existen.
# Misma regla que ``estado_de`` y ``mercado_de`` (las usa el doble en memoria).
_SCRIPT_ESTADO = """
def e = params._source.evento;
if (e == null) { return; }
if (e.estadoNuevo != null) { emit(e.estadoNuevo.toString()); return; }
if (e.estado != null && e.tipo != null && e.tipo.toString().startsWith('Orden')) {
  emit(e.estado.toString()); return;
}
String tipo = params._source.tipo;
if (tipo == 'OrdenCancelada' && e.motivo == 'VENCIMIENTO') { emit('EXPIRADA'); return; }
if (params.porTipo.containsKey(tipo)) { emit(params.porTipo[tipo]); }
"""
_SCRIPT_MERCADO = """
def e = params._source.evento;
if (e == null) { return; }
def m = e.mercadoCodigo != null ? e.mercadoCodigo : e.mercado;
if (m != null && !(m instanceof Map)) { emit(m.toString().toUpperCase()); }
"""
CAMPOS_EN_EJECUCION = {
    'estado': {'type': 'keyword', 'script': {'source': _SCRIPT_ESTADO, 'params': {'porTipo': ESTADO_POR_TIPO}}},
    'mercado': {'type': 'keyword', 'script': {'source': _SCRIPT_MERCADO}},
}


def estado_de(registro: dict) -> str | None:
    """Estado de la orden que deja este registro, o None si el evento no lo dice."""
    evento = registro.get('evento') or {}
    if evento.get('estadoNuevo') is not None:
        return str(evento['estadoNuevo'])
    tipo = registro.get('tipo', '')
    if evento.get('estado') is not None and str(evento.get('tipo', '')).startswith('Orden'):
        return str(evento['estado'])
    if tipo == 'OrdenCancelada' and evento.get('motivo') == 'VENCIMIENTO':
        return 'EXPIRADA'
    return ESTADO_POR_TIPO.get(tipo)


def mercado_de(registro: dict) -> str | None:
    evento = registro.get('evento') or {}
    valor = evento.get('mercadoCodigo') if evento.get('mercadoCodigo') is not None else evento.get('mercado')
    if valor is None or isinstance(valor, dict):
        return None
    return str(valor).upper()


def _iso(momento: datetime) -> str:
    return momento.astimezone(UTC).isoformat().replace('+00:00', 'Z')


@dataclass(frozen=True)
class FiltroAuditoria:
    """Filtros de ``GET /auditoria/eventos`` (S6-06). Todos opcionales y combinables (AND)."""

    usuario_id: str | None = None
    orden_id: str | None = None
    ticker: str | None = None
    tipos: tuple[str, ...] = ()
    estado: str | None = None
    desde: datetime | None = None  # incluido
    hasta: datetime | None = None  # excluido

    def consulta(self, antes: int | None = None) -> dict:
        condiciones: list[dict] = []
        for campo, valor in (('usuarioId', self.usuario_id), ('ordenId', self.orden_id), ('ticker', self.ticker)):
            if valor:
                condiciones.append({'term': {campo: valor}})
        if self.tipos:
            condiciones.append({'terms': {'tipo': list(self.tipos)}})
        if self.estado:
            condiciones.append({'term': {'estado': self.estado}})
        rango = {}
        if self.desde is not None:
            rango['gte'] = _iso(self.desde)
        if self.hasta is not None:
            rango['lt'] = _iso(self.hasta)
        if rango:
            condiciones.append({'range': {'ocurridoEn': rango}})
        if antes is not None:
            condiciones.append({'range': {'secuencia': {'lt': antes}}})
        return {'bool': {'filter': condiciones}} if condiciones else {'match_all': {}}

    def admite(self, registro: dict) -> bool:
        """La misma regla que ``consulta``, en Python (para el doble en memoria)."""
        ocurrido = datetime.fromisoformat(registro['ocurridoEn'])
        return all((
            not self.usuario_id or registro.get('usuarioId') == self.usuario_id,
            not self.orden_id or registro.get('ordenId') == self.orden_id,
            not self.ticker or registro.get('ticker') == self.ticker,
            not self.tipos or registro.get('tipo') in self.tipos,
            not self.estado or estado_de(registro) == self.estado,
            self.desde is None or ocurrido >= self.desde,
            self.hasta is None or ocurrido < self.hasta,
        ))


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
        return self.buscar(FiltroAuditoria(), limite, antes)

    def buscar(self, filtro: FiltroAuditoria, limite: int, antes: int | None = None) -> list[dict]:
        """Registros que cumplen el filtro, del más reciente al más antiguo.

        Pagina con ``search_after`` sobre la secuencia (única y creciente): ``antes`` es la
        secuencia del último registro de la página anterior. No usa ``from``, que se vuelve
        caro con volúmenes grandes."""
        extra = {'search_after': [antes]} if antes is not None else {}
        respuesta = self.cliente.search(
            index=self.patron,
            size=limite,
            sort=[{'secuencia': 'desc'}],
            query=filtro.consulta(),
            runtime_mappings=CAMPOS_EN_EJECUCION,
            track_total_hits=False,
            ignore_unavailable=True,
            allow_no_indices=True,
            **extra,
        )
        return [hit['_source'] for hit in respuesta['hits']['hits']]

    def de_orden(self, orden_id: str) -> list[dict]:
        """Todos los registros de una orden en el orden en que se encadenaron."""
        respuesta = self.cliente.search(
            index=self.patron,
            size=MAXIMO_EVENTOS_ORDEN,
            sort=[{'secuencia': 'asc'}],
            query={'term': {'ordenId': orden_id}},
            track_total_hits=False,
            ignore_unavailable=True,
            allow_no_indices=True,
        )
        return [hit['_source'] for hit in respuesta['hits']['hits']]

    def de_mercado(self, codigo: str, desde: datetime, hasta: datetime) -> list[dict]:
        """Aperturas, cierres y cambios de horario del mercado entre dos momentos (incluidos)."""
        respuesta = self.cliente.search(
            index=self.patron,
            size=MAXIMO_EVENTOS_MERCADO,
            sort=[{'secuencia': 'asc'}],
            query={'bool': {'filter': [
                {'terms': {'tipo': list(TIPOS_MERCADO)}},
                {'term': {'mercado': codigo.upper()}},
                {'range': {'ocurridoEn': {'gte': _iso(desde), 'lte': _iso(hasta)}}},
            ]}},
            runtime_mappings=CAMPOS_EN_EJECUCION,
            track_total_hits=False,
            ignore_unavailable=True,
            allow_no_indices=True,
        )
        return [hit['_source'] for hit in respuesta['hits']['hits']]

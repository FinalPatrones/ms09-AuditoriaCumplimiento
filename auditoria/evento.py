"""Lectura de los eventos de negocio que llegan por /soporte.

Contrato común (igual que ms05 y ms08): JSON **plano**, con el sobre y los datos al
mismo nivel:

    {"eventId": "uuid", "tipo": "OrdenCreada", "version": 1, "productor": "ms04",
     "ocurridoEn": "2026-11-10T15:00:00Z", "ordenId": "...", "usuarioId": "...", ...}

ms09 guarda el evento **tal como llegó** (campo ``evento``) y copia al nivel superior lo
que se busca: tipo, productor, fecha, usuario, orden y ticker.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

CAMPOS_SOBRE = ('eventId', 'tipo', 'version', 'ocurridoEn', 'productor')
# Datos del evento que se copian al nivel superior para filtrar (S6-06).
CAMPOS_BUSQUEDA = ('usuarioId', 'ordenId', 'ticker')


class EventoInvalido(ValueError):
    """El mensaje no cumple el contrato del sobre: va a la DLQ."""


@dataclass(frozen=True)
class Evento:
    event_id: str
    tipo: str
    ocurrido_en: datetime
    original: dict

    def indice(self, prefijo: str) -> str:
        """Índice mensual por la fecha del evento. Es determinista: un reintento cae
        en el mismo índice y el ``_id`` (eventId) lo frena como duplicado."""
        return f'{prefijo}-{self.ocurrido_en:%Y.%m}'

    def contenido(self, registrado_en: datetime) -> dict:
        """Lo que se encadena (sin secuencia ni hashes)."""
        contenido = {
            'eventId': self.event_id,
            'tipo': self.tipo,
            'ocurridoEn': _iso(self.ocurrido_en),
            'registradoEn': _iso(registrado_en),
            'evento': self.original,
        }
        productor = self.original.get('productor')
        if isinstance(productor, str) and productor:
            contenido['productor'] = productor
        version = self.original.get('version')
        if isinstance(version, int) and not isinstance(version, bool):
            contenido['version'] = version
        datos = datos_de(self.original)
        for campo in CAMPOS_BUSQUEDA:
            valor = datos.get(campo)
            if isinstance(valor, str | int) and not isinstance(valor, bool) and str(valor):
                contenido[campo] = str(valor)
        return contenido


def _iso(momento: datetime) -> str:
    return momento.astimezone(UTC).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def datos_de(sobre: dict) -> dict:
    """Los datos del evento: ``datos`` si viene anidado (formato viejo) o los campos fuera del sobre."""
    datos = sobre.get('datos')
    if isinstance(datos, dict):
        return datos
    return {clave: valor for clave, valor in sobre.items() if clave not in CAMPOS_SOBRE}


def _sin_constantes(constante: str):
    # NaN e Infinity no son JSON estándar y no tienen forma canónica para el hash.
    raise ValueError(f'{constante} no es un valor JSON válido')


def leer_evento(cuerpo: bytes) -> Evento:
    try:
        sobre = json.loads(cuerpo, parse_constant=_sin_constantes)
    except (TypeError, ValueError, UnicodeDecodeError) as exc:
        raise EventoInvalido('el cuerpo no es JSON válido') from exc
    if not isinstance(sobre, dict):
        raise EventoInvalido('el sobre debe ser un objeto JSON')
    try:
        event_id = str(uuid.UUID(str(sobre.get('eventId'))))
    except ValueError as exc:
        raise EventoInvalido('eventId ausente o no es un UUID') from exc
    tipo = sobre.get('tipo')
    if not isinstance(tipo, str) or not tipo:
        raise EventoInvalido('tipo ausente')
    ocurrido = sobre.get('ocurridoEn')
    try:
        ocurrido_en = datetime.fromisoformat(ocurrido)
    except (TypeError, ValueError) as exc:
        raise EventoInvalido('ocurridoEn ausente o no es una fecha ISO 8601') from exc
    if ocurrido_en.tzinfo is None:
        raise EventoInvalido('ocurridoEn sin zona horaria')
    return Evento(event_id=event_id, tipo=tipo, ocurrido_en=ocurrido_en.astimezone(UTC), original=sobre)

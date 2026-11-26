"""Sobre de los eventos que publica ms09.

Es el sobre **plano** del contrato común (igual que ms01, ms04 y ms05, y el que lee
``EventoRecibido`` de ms01): el sobre y los datos van al mismo nivel.

    {"eventId": "uuid", "tipo": "UsuarioRestringido", "version": 1, "productor": "ms09",
     "ocurridoEn": "2026-11-12T15:00:00.000000Z", "usuarioId": "uuid", "motivo": "..."}
"""

import json
import uuid
from datetime import UTC, datetime

PRODUCTOR = 'ms09'
VERSION = 1
CAMPOS_SOBRE = ('eventId', 'tipo', 'version', 'ocurridoEn', 'productor')

USUARIO_RESTRINGIDO = 'UsuarioRestringido'
RESTRICCION_LEVANTADA = 'RestriccionLevantada'
ANOMALIA_DETECTADA = 'AnomaliaDetectada'
CASO_FRAUDE_ACTUALIZADO = 'CasoFraudeActualizado'


def iso(momento: datetime) -> str:
    """ISO 8601 en UTC con ``Z`` (``Instant.parse`` de ms01 lo lee sin ambigüedad).

    Sin truncar: ms01 descarta un evento más viejo que el último cambio de estado, y
    truncar podría dejarlo apenas antes."""
    return momento.astimezone(UTC).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def crear_sobre(tipo: str, ocurrido_en: datetime, datos: dict, event_id: uuid.UUID | None = None) -> dict:
    sobre = {
        'eventId': str(event_id or uuid.uuid4()),
        'tipo': tipo,
        'version': VERSION,
        'ocurridoEn': iso(ocurrido_en),
        'productor': PRODUCTOR,
    }
    # Los opcionales sin valor no viajan (ms01 trata la ausencia como "sin motivo").
    sobre.update({k: v for k, v in datos.items() if k not in CAMPOS_SOBRE and v is not None})
    return sobre


def serializar(sobre: dict) -> bytes:
    return json.dumps(sobre, ensure_ascii=False, separators=(',', ':')).encode('utf-8')

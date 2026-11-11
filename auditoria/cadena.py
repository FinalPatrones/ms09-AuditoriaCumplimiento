"""Encadenamiento por hash del registro de auditoría (S5-03, HU-48, RF-19).

Es el único módulo que sabe calcular y verificar la cadena. Se revisa a mano: de él
depende el no repudio.

Cada registro guarda ``secuencia`` (1, 2, 3…), ``hashAnterior`` (el ``hash`` del
registro previo; el primero usa ``GENESIS``) y su propio ``hash``:

    hash = SHA-256( json_canonico(registro sin hash ni hashAnterior) + hashAnterior )

``json_canonico`` ordena las claves, no deja espacios y escribe UTF-8, así el mismo
contenido da siempre los mismos bytes, también al releerlo de Elasticsearch.

La verificación recorre los registros por ``secuencia`` y se detiene en la primera
ruptura:

- ``SECUENCIA_FALTANTE``: falta un número (se borró un registro).
- ``SECUENCIA_REPETIDA``: un número aparece de nuevo o va hacia atrás.
- ``ENLACE_ROTO``: ``hashAnterior`` no es el ``hash`` del registro previo (se reescribió
  un registro anterior y se recalculó su hash, o se insertó uno a mano).
- ``HASH_ALTERADO``: el contenido no corresponde a su ``hash`` (se editó el registro).
- ``REGISTRO_INVALIDO``: le faltan los campos de la cadena.
"""

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass

GENESIS = '0' * 64
CAMPOS_CADENA = ('hash', 'hashAnterior')

SECUENCIA_FALTANTE = 'SECUENCIA_FALTANTE'
SECUENCIA_REPETIDA = 'SECUENCIA_REPETIDA'
ENLACE_ROTO = 'ENLACE_ROTO'
HASH_ALTERADO = 'HASH_ALTERADO'
REGISTRO_INVALIDO = 'REGISTRO_INVALIDO'


@dataclass(frozen=True)
class Cabeza:
    """Último eslabón de la cadena: de aquí cuelga el siguiente registro."""

    secuencia: int
    hash: str


@dataclass(frozen=True)
class Ruptura:
    secuencia: int | None
    event_id: str | None
    motivo: str


@dataclass(frozen=True)
class Verificacion:
    integra: bool
    revisados: int
    ultima: Cabeza | None
    ruptura: Ruptura | None


def json_canonico(valor) -> bytes:
    return json.dumps(valor, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


def calcular_hash(registro: dict) -> str:
    contenido = {clave: valor for clave, valor in registro.items() if clave not in CAMPOS_CADENA}
    return hashlib.sha256(json_canonico(contenido) + registro['hashAnterior'].encode('ascii')).hexdigest()


def encadenar(contenido: dict, cabeza: Cabeza | None) -> dict:
    """Registro listo para guardar: ``contenido`` + secuencia, hashAnterior y hash."""
    registro = {clave: valor for clave, valor in contenido.items() if clave not in CAMPOS_CADENA}
    registro['secuencia'] = 1 if cabeza is None else cabeza.secuencia + 1
    registro['hashAnterior'] = GENESIS if cabeza is None else cabeza.hash
    registro['hash'] = calcular_hash(registro)
    return registro


def _ruptura(registro: dict, esperada: int, anterior: str) -> str | None:
    secuencia = registro.get('secuencia')
    if not isinstance(secuencia, int) or isinstance(secuencia, bool) \
            or not isinstance(registro.get('hashAnterior'), str) or not isinstance(registro.get('hash'), str):
        return REGISTRO_INVALIDO
    if secuencia > esperada:
        return SECUENCIA_FALTANTE
    if secuencia < esperada:
        return SECUENCIA_REPETIDA
    if registro['hashAnterior'] != anterior:
        return ENLACE_ROTO
    try:
        recalculado = calcular_hash(registro)
    except (TypeError, ValueError, UnicodeEncodeError):
        return REGISTRO_INVALIDO
    if recalculado != registro['hash']:
        return HASH_ALTERADO
    return None


def verificar(registros: Iterable[dict]) -> Verificacion:
    """Verifica registros ordenados por ``secuencia`` ascendente, desde el primero."""
    anterior = GENESIS
    esperada = 1
    revisados = 0
    ultima = None
    for registro in registros:
        revisados += 1
        motivo = _ruptura(registro, esperada, anterior)
        if motivo is not None:
            secuencia = registro.get('secuencia')
            return Verificacion(
                integra=False,
                revisados=revisados,
                ultima=ultima,
                ruptura=Ruptura(
                    secuencia=secuencia if isinstance(secuencia, int) else None,
                    event_id=registro.get('eventId'),
                    motivo=motivo,
                ),
            )
        anterior = registro['hash']
        ultima = Cabeza(registro['secuencia'], registro['hash'])
        esperada += 1
    return Verificacion(integra=True, revisados=revisados, ultima=ultima, ruptura=None)

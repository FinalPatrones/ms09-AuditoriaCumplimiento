"""Resolución de la cédula del usuario contra ms01 (S7-06, opción B).

El evento ``UsuarioRegistrado`` NO trae el documento: por minimización de datos, la cédula
se guarda cifrada en ms01 y no viaja por el bus. Para poder identificar al usuario de una
operación auditada por su cédula, ms09 la pide **bajo demanda** a ms01 por la red backend:

    GET http://ms01:8080/interno/usuarios/{id}/datos-broker  →  identidad.numeroDocumento

Ese endpoint interno solo existe en la red backend (inf01 responde 404 a ``/interno/``) y no
lleva JWT. Devuelve el número de documento ya descifrado junto con su tipo (CC, CE, PASAPORTE).

Es un enriquecimiento **opcional y tolerante a fallos**: si ms01 no responde, tarda o el
usuario no tiene datos de bróker, se devuelve ``None`` y la auditoría se muestra igual (sin
la cédula). Nunca se registra el cuerpo de la respuesta en los logs (datos personales).
"""

import logging
import uuid

import httpx
from django.conf import settings

log = logging.getLogger(__name__)


def _url(usuario_id: str) -> str:
    return f'{settings.MS01_URL.rstrip("/")}/interno/usuarios/{usuario_id}/datos-broker'


def _es_uuid(valor) -> bool:
    try:
        uuid.UUID(str(valor))
    except (ValueError, TypeError, AttributeError):
        return False
    return True


def _texto(valor) -> str:
    return valor.strip() if isinstance(valor, str) else ''


def obtener_identidad(usuario_id: str, http=None) -> dict | None:
    """Cédula y nombre del usuario desde ms01, o ``None`` si no se pudo obtener.

    Devuelve ``{'tipoDocumento': 'CC', 'numeroDocumento': '1012345678', 'nombre': 'Ana Gómez'}``
    con solo las claves que ms01 trajo, o ``None`` si no trajo ni cédula ni nombre.
    El nombre (``nombre`` + ``apellido``) solo lo usa el detalle de un caso de fraude; el
    registro de auditoría sigue mostrando únicamente la cédula (``obtener_cedula``).
    No propaga excepciones: cualquier fallo (red, timeout, 404, 5xx, cuerpo inválido) se
    registra como aviso y se traduce a ``None`` para no tumbar la consulta.
    """
    if not _es_uuid(usuario_id):
        return None
    try:
        respuesta = (http or httpx).get(_url(usuario_id), timeout=settings.MS01_TIMEOUT_SEGUNDOS)
    except httpx.HTTPError as exc:
        log.warning('ms01 no respondió al resolver la identidad (%s)', type(exc).__name__)
        return None
    if respuesta.status_code == 404:
        return None  # el usuario no tiene datos de bróker todavía
    if not respuesta.is_success:
        log.warning('ms01 respondió %s al resolver la identidad', respuesta.status_code)
        return None
    try:
        identidad = (respuesta.json() or {}).get('identidad') or {}
    except (ValueError, AttributeError):
        log.warning('ms01 devolvió un cuerpo inválido al resolver la identidad')
        return None
    if not isinstance(identidad, dict):
        return None
    datos = {}
    if numero := _texto(identidad.get('numeroDocumento')):
        datos['numeroDocumento'] = numero
        if tipo := _texto(identidad.get('tipoDocumento')):
            datos['tipoDocumento'] = tipo
    if nombre := ' '.join(p for p in (_texto(identidad.get('nombre')), _texto(identidad.get('apellido'))) if p):
        datos['nombre'] = nombre
    return datos or None


def obtener_cedula(usuario_id: str, http=None) -> dict | None:
    """Cédula del usuario desde ms01, o ``None`` si no se pudo obtener.

    Devuelve ``{'tipoDocumento': 'CC', 'numeroDocumento': '1012345678'}`` o ``None``.
    Nunca incluye el nombre: es lo que muestra el registro de auditoría (S7-06).
    """
    datos = obtener_identidad(usuario_id, http=http) or {}
    if 'numeroDocumento' not in datos:
        return None
    cedula = {'numeroDocumento': datos['numeroDocumento']}
    if 'tipoDocumento' in datos:
        cedula['tipoDocumento'] = datos['tipoDocumento']
    return cedula


class ResolutorCedulas:
    """Resuelve varias cédulas en una misma petición sin repetir llamadas a ms01.

    Cachea por ``usuarioId`` durante la vida de la request (incluido el ``None`` de los que
    fallan o no tienen datos), así una lista de 50 eventos de 3 usuarios hace 3 llamadas.
    Reutiliza una sola conexión httpx para todas.
    """

    def __init__(self, http=None):
        self._http = http
        self._cache: dict[str, dict | None] = {}
        self._propio = None

    def _cliente(self):
        if self._http is not None:
            return self._http
        if self._propio is None:
            self._propio = httpx.Client()
        return self._propio

    def cedula(self, usuario_id) -> dict | None:
        if not usuario_id:
            return None
        clave = str(usuario_id)
        if clave not in self._cache:
            self._cache[clave] = obtener_cedula(clave, http=self._cliente())
        return self._cache[clave]

    def cerrar(self):
        if self._propio is not None:
            self._propio.close()
            self._propio = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.cerrar()

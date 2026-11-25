"""Datos personales en el registro de auditoría (S6-06, S7-06, regla de AUD-172).

Política de minimización de datos (S7-06): en las respuestas de los endpoints de consulta
de auditoría el único dato personal del usuario que se expone es la **cédula** (su número
de documento de identidad). Cualquier otro dato personal o sensible —contraseñas, tokens,
correos, teléfonos, direcciones, nombres, fecha de nacimiento, IP, cuentas bancarias…— se
oculta por diseño, tanto en los campos estructurados del registro como dentro del payload
``evento`` serializado, y a cualquier profundidad.

A diferencia de S6-06, la restricción ya **no depende del rol**: el oficial de cumplimiento
y el administrador reciben los mismos datos personales (solo la cédula). El control de
acceso por rol (RBAC) se mantiene en la vista: decide quién puede consultar la auditoría,
no qué datos personales ve. Así se evita depender del ocultamiento en el frontend: el
contrato que sale de la API ya viene restringido.

El registro guardado en db06 no cambia: se sanitiza la copia que sale por la API. El hash
sigue siendo el del documento original, así que la verificación de la cadena se hace en
ms09 con los datos completos.

Diseño de la sanitización (defensa en profundidad):

- **Lista blanca de identidad** (``CAMPOS_CEDULA``): los nombres de campo que representan la
  cédula se conservan tal cual. Es el único dato personal que se deja pasar.
- **Lista negra de datos personales y secretos** (``CAMPOS_OCULTOS``): cualquier campo cuyo
  nombre (sin ``_`` y en minúsculas) sea PII conocida o un secreto se reemplaza por ``***``.
  Incluye los documentos que no son la cédula (pasaporte, tax_id…) y, como salvaguarda,
  familias de secretos por subcadena (``token``, ``secret``, ``clave``, ``password``…).

Los identificadores internos (``usuarioId``, ``ordenId``, ``eventId``, ``actorId``…) no son
datos personales por sí solos y se conservan: son los que permiten seguir el rastro.
"""

OCULTO = '***'

# Único dato personal que se expone (S7-06): la cédula / número de documento de identidad.
# ms01 publica la identificación como ``numeroDocumento`` junto con ``tipoDocumento``.
CAMPOS_CEDULA = frozenset({
    'cedula', 'numerodocumento', 'numeroidentificacion', 'documentoidentidad',
})

# Datos personales (PII) y datos de contacto/ubicación que NO se exponen.
#
# Nota de diseño: ``identificacion`` NO está en esta lista. ms01 publica la cédula dentro
# de un objeto ``identificacion = {tipoDocumento, numeroDocumento, ...}``; es un contenedor,
# no un valor en sí. Al descender en él, ``numeroDocumento`` (la cédula) se conserva y los
# demás campos (``tipoDocumento``, ``fechaNacimiento``, países…) se ocultan uno a uno. En
# cambio ``direccion`` sí se oculta entera: todo su contenido es PII de ubicación.
CAMPOS_PERSONALES = frozenset({
    'nombre', 'nombres', 'apellido', 'apellidos', 'nombrecompleto', 'razonsocial',
    'correo', 'email', 'correoelectronico', 'telefono', 'celular', 'whatsapp', 'telegramchatid',
    'documento', 'tipodocumento', 'taxid', 'taxidtype', 'tipoidentificacion',
    'pasaporte', 'fechanacimiento', 'direccion', 'direccionlinea1', 'direccionlinea2', 'linea',
    'ciudad', 'codigopostal', 'departamento', 'paisciudadania', 'paisnacimiento',
    'paisresidenciafiscal', 'ip', 'direccionip', 'useragent', 'cuentabancaria', 'numerocuenta',
    'avatar', 'foto', 'firma', 'huella', 'huelladocumento',
})

# Subcadenas que marcan un secreto o credencial, sin importar el resto del nombre del campo.
# Salvaguarda ante campos nuevos que nunca deberían salir en claro por la auditoría.
SUBCADENAS_SECRETAS = (
    'contrasena', 'contrasenia', 'password', 'passwd', 'clave', 'secret', 'secreto',
    'token', 'apikey', 'authorization', 'autorizacion', 'credential', 'credencial',
    'privatekey', 'llaveprivada', 'otp', 'codigomfa',
)


def _normalizar(campo: str) -> str:
    return campo.replace('_', '').replace('-', '').lower()


def es_cedula(campo: str) -> bool:
    """El campo es la cédula / número de documento de identidad (único PII que se expone)."""
    return _normalizar(campo) in CAMPOS_CEDULA


def es_secreto(campo: str) -> bool:
    """El campo es una credencial o secreto (contraseña, token, clave, apiKey…)."""
    normal = _normalizar(campo)
    return any(marca in normal for marca in SUBCADENAS_SECRETAS)


def es_personal(campo: str) -> bool:
    """El campo es un dato personal o sensible que debe ocultarse (todo PII salvo la cédula)."""
    if es_cedula(campo):
        return False
    return _normalizar(campo) in CAMPOS_PERSONALES or es_secreto(campo)


def sanitizar(valor):
    """Copia de ``valor`` con solo la cédula visible: el resto de los datos personales y
    secretos se reemplazan por ``***`` (a cualquier profundidad). La cédula se conserva.

    No muta la entrada: devuelve estructuras nuevas.
    """
    if isinstance(valor, dict):
        return {
            campo: (OCULTO if es_personal(campo) and v is not None else sanitizar(v))
            for campo, v in valor.items()
        }
    if isinstance(valor, list):
        return [sanitizar(v) for v in valor]
    if isinstance(valor, tuple):
        return tuple(sanitizar(v) for v in valor)
    return valor


# Alias de compatibilidad: el nombre histórico ``enmascarar`` se mantiene para no romper a
# quien lo importe. La política nueva (S7-06) deja visible la cédula.
enmascarar = sanitizar

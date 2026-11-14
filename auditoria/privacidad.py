"""Datos personales en el registro de auditoría (S6-06, regla de AUD-172).

Solo el oficial de cumplimiento (el rol legal) ve los eventos completos. El administrador
también consulta la auditoría y la traza de una orden para soporte operativo, pero recibe
los datos personales enmascarados: identificación, contacto, dirección y nombres. Los
identificadores internos (``usuarioId``, ``ordenId``) no son datos personales por sí solos
y se mantienen para poder seguir el rastro.

El registro guardado en db06 no cambia: se enmascara la copia que sale por la API. El
hash sigue siendo el del documento original, así que la verificación de la cadena sigue
haciéndose en ms09 con los datos completos.
"""

OCULTO = '***'

CAMPOS_PERSONALES = frozenset({
    'nombre', 'nombres', 'apellido', 'apellidos', 'nombrecompleto', 'razonsocial',
    'correo', 'email', 'correoelectronico', 'telefono', 'celular', 'whatsapp', 'telegramchatid',
    'documento', 'numerodocumento', 'tipodocumento', 'identificacion', 'numeroidentificacion', 'taxid',
    'fechanacimiento', 'direccion', 'direccionlinea1', 'direccionlinea2', 'ciudad', 'codigopostal',
    'departamento', 'ip', 'useragent', 'cuentabancaria', 'numerocuenta',
})


def es_personal(campo: str) -> bool:
    return campo.replace('_', '').lower() in CAMPOS_PERSONALES


def enmascarar(valor):
    """Copia de ``valor`` con los datos personales reemplazados por ``***`` (a cualquier profundidad)."""
    if isinstance(valor, dict):
        return {campo: OCULTO if es_personal(campo) and v is not None else enmascarar(v)
                for campo, v in valor.items()}
    if isinstance(valor, list):
        return [enmascarar(v) for v in valor]
    return valor

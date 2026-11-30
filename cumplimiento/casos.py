"""Casos de fraude: identificar y gestionar usuarios fraudulentos (S7-08, AUD-312).

Un caso agrupa las anomalías de un usuario y lleva la investigación hasta confirmarlo o
descartarlo. Reglas:

- **Apertura automática.** Una anomalía nueva se vincula al caso activo del usuario. Si no
  tiene uno, se abre solo cuando la anomalía restringió al usuario o cuando es la segunda
  en ``FRAUDE_DIAS_REINCIDENCIA`` días. A mano lo abren el oficial de cumplimiento o el
  administrador.
- **Un caso activo por usuario** (``ABIERTO`` o ``EN_INVESTIGACION``).
- **Confirmar** marca al usuario como fraudulento: queda restringido **sin vencimiento**
  (``origen=FRAUDE``; si ya tenía una restricción vigente, se convierte) y se publica
  ``UsuarioRestringido`` (ms01 lo pasa a Operaciones Restringidas y ms08 le avisa). Sus
  anomalías del caso quedan ``CONFIRMADA``.
- **Descartar** cierra el caso; si estaba confirmado, levanta la restricción por fraude.
  Las anomalías aún sin revisar quedan ``DESCARTADA``.
- **Trazabilidad.** Cada paso es una ``AccionCaso`` (no se edita ni se borra) y viaja como
  ``CasoFraudeActualizado`` por el outbox: vuelve por el Shovel a ``/soporte``, el
  consumidor de auditoría lo encadena en db06 y ms08 avisa a administradores y oficiales.

Todo ocurre en la transacción del llamador: caso, acción, restricción y eventos se guardan
juntos o no se guarda nada.
"""

import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from . import restricciones
from .models import AccionCaso, Anomalia, CasoFraude, Restriccion
from .sobre import CASO_FRAUDE_ACTUALIZADO

log = logging.getLogger(__name__)

Estado = CasoFraude.Estado
RESUMEN_MINIMO, RESUMEN_MAXIMO = 5, 500
NOTA_MAXIMA = 2000
TRANSICIONES = {
    Estado.ABIERTO: (Estado.EN_INVESTIGACION, Estado.CONFIRMADO, Estado.DESCARTADO),
    Estado.EN_INVESTIGACION: (Estado.CONFIRMADO, Estado.DESCARTADO),
    # Confirmado por error: se descarta y se levanta la restricción por fraude.
    Estado.CONFIRMADO: (Estado.DESCARTADO,),
    # Reabrir un caso descartado (si el usuario no tiene otro activo).
    Estado.DESCARTADO: (Estado.EN_INVESTIGACION,),
}
# Cerrar un caso pide explicar por qué.
REQUIEREN_NOTA = (Estado.CONFIRMADO, Estado.DESCARTADO)


class DatosInvalidos(ValueError):
    def __init__(self, campos: dict[str, str]):
        super().__init__(', '.join(f'{k}: {v}' for k, v in campos.items()))
        self.campos = campos


class CasoActivoExiste(Exception):
    def __init__(self, caso: CasoFraude):
        super().__init__(f'El usuario {caso.usuario_id} ya tiene el caso activo {caso.numero}')
        self.caso = caso


class TransicionInvalida(Exception):
    pass


def cedula_de(usuario_id: uuid.UUID) -> str:
    """La cédula del usuario pedida a ms01, o ``''`` si no la tiene o ms01 no responde.

    Es la **misma fuente que el registro de auditoría** (S7-06, opción B):
    ``GET /interno/usuarios/{id}/datos-broker`` resuelto por ``auditoria.identidad_ms01``.
    Así la cédula sale igual en los tres módulos del oficial (búsqueda, alertas y casos).
    Es el único dato personal que ms09 muestra; nunca viaja por los eventos."""
    # pylint: disable-next=import-outside-toplevel  # evita el ciclo con auditoria al cargar
    from auditoria.identidad_ms01 import obtener_cedula
    datos = obtener_cedula(str(usuario_id))
    return (datos or {}).get('numeroDocumento', '')[:30] if datos else ''


def nombre_de(usuario_id: uuid.UUID) -> str:
    """Nombre completo del usuario (``nombre`` + ``apellido``) pedido a ms01, o ``''``.

    Misma fuente que la cédula (``GET /interno/usuarios/{id}/datos-broker``). Solo lo
    muestra el detalle de un caso de fraude, para que el oficial, el administrador y la
    junta identifiquen a la persona investigada; no se guarda ni viaja por los eventos."""
    # pylint: disable-next=import-outside-toplevel  # evita el ciclo con auditoria al cargar
    from auditoria.identidad_ms01 import obtener_identidad
    datos = obtener_identidad(str(usuario_id))
    return (datos or {}).get('nombre', '')


class ResolutorCedulas:
    """Resuelve cédulas por ``usuario_id`` sin repetir el trabajo en una misma petición.

    Centraliza la resolución en ``cedula_de`` (ms01) y cachea el resultado por usuario
    (incluido el ``''`` de los que no la tienen), así una lista de N anomalías de K
    usuarios hace K resoluciones."""

    def __init__(self):
        self._cache: dict[uuid.UUID, str] = {}

    def cedula(self, usuario_id: uuid.UUID) -> str:
        if usuario_id not in self._cache:
            self._cache[usuario_id] = cedula_de(usuario_id)
        return self._cache[usuario_id]


def usuarios_con_cedula(cedula: str) -> list[uuid.UUID]:
    """``usuario_id`` cuya cédula es ``cedula``, para filtrar las alertas por cédula.

    ``Anomalia`` solo guarda ``usuario_id`` y ms01 no ofrece búsqueda inversa
    (documento → usuario), así que se toman los usuarios que aparecen en la cadena de
    auditoría (db06), se resuelve su cédula en ms01 (con caché por usuario) y se devuelven
    los que coinciden. Tolerante a fallos: si db06 o ms01 no responden, lo que no se pueda
    resolver simplemente no entra. Acotado por ``CEDULA_BUSQUEDA_MAXIMA``.
    """
    cedula = (cedula or '').strip()
    if not cedula:
        return []
    # pylint: disable-next=import-outside-toplevel  # evita el ciclo con auditoria al cargar
    from auditoria.almacen import AlmacenAuditoria
    try:
        registros = AlmacenAuditoria.desde_settings().recientes(settings.CEDULA_BUSQUEDA_MAXIMA)
    except Exception as exc:  # pylint: disable=broad-exception-caught  # el filtro es opcional
        log.warning('No se pudieron listar usuarios para la cédula %s: %s', cedula[:4], type(exc).__name__)
        return []
    resolutor = ResolutorCedulas()
    encontrados: list[uuid.UUID] = []
    vistos: set[uuid.UUID] = set()
    for registro in registros:
        ident = _uuid(registro.get('usuarioId'))
        if ident is None or ident in vistos:
            continue
        vistos.add(ident)
        if resolutor.cedula(ident) == cedula:
            encontrados.append(ident)
    return encontrados


def _uuid(valor) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(valor)) if valor else None
    except (ValueError, TypeError):
        return None


def activo(usuario_id: uuid.UUID) -> CasoFraude | None:
    return CasoFraude.objects.filter(
        usuario_id=usuario_id, estado__in=(Estado.ABIERTO, Estado.EN_INVESTIGACION)).first()


def fraudulento(usuario_id: uuid.UUID) -> CasoFraude | None:
    """El caso confirmado más reciente del usuario, si está marcado como fraudulento."""
    return (CasoFraude.objects.filter(usuario_id=usuario_id, estado=Estado.CONFIRMADO)
            .order_by('-actualizado_en').first())


def _texto(valor, campo: str, minimo: int, maximo: int, obligatorio: bool) -> str:
    if valor is not None and not isinstance(valor, str):
        raise DatosInvalidos({campo: 'debe ser texto'})
    texto = (valor or '').strip()
    if not texto and not obligatorio:
        return ''
    if not minimo <= len(texto) <= maximo:
        raise DatosInvalidos({campo: f'entre {minimo} y {maximo} caracteres'})
    return texto


def _roles(roles) -> str:
    return ','.join(sorted(r for r in (roles or ()) if r))[:120]


def _publicar(caso: CasoFraude, accion: AccionCaso) -> None:
    restricciones.encolar(CASO_FRAUDE_ACTUALIZADO, accion.creada_en, {
        'casoId': str(caso.id),
        'numero': caso.numero,
        'usuarioId': str(caso.usuario_id),
        'numeroDocumento': caso.numero_documento or None,
        'origen': caso.origen,
        'resumen': caso.resumen,
        'accion': accion.tipo,
        'estado': caso.estado,
        'estadoAnterior': accion.estado_anterior or None,
        'fraudulento': caso.estado == Estado.CONFIRMADO,
        'anomalias': caso.anomalias.count(),
        'anomaliaId': str(accion.anomalia_id) if accion.anomalia_id else None,
        'actorId': str(accion.actor_id) if accion.actor_id else None,
        'restringido': caso.restriccion is not None and caso.restriccion.vigente,
    }, event_id=accion.evento)


def _accion(caso: CasoFraude, tipo: str, actor_id, roles, detalle: str = '', estado_anterior: str = '',
            anomalia: Anomalia | None = None) -> AccionCaso:
    ahora = timezone.now()
    accion = AccionCaso.objects.create(
        caso=caso, tipo=tipo, actor_id=actor_id, actor_roles=_roles(roles), estado_anterior=estado_anterior,
        estado_nuevo=caso.estado if estado_anterior or tipo == AccionCaso.Tipo.APERTURA else '',
        detalle=detalle, anomalia=anomalia, evento=uuid.uuid4(), creada_en=ahora)
    caso.actualizado_en = ahora
    caso.save(update_fields=['actualizado_en'])
    _publicar(caso, accion)
    return accion


def abrir(usuario_id: uuid.UUID, resumen, actor_id: uuid.UUID | None, roles=(), anomalias=(),
          origen: str = CasoFraude.Origen.MANUAL) -> CasoFraude:
    """Abre el caso del usuario con sus anomalías.

    :raises DatosInvalidos: resumen de 5 a 500 caracteres.
    :raises CasoActivoExiste: el usuario ya tiene un caso activo.
    """
    resumen = _texto(resumen, 'resumen', RESUMEN_MINIMO, RESUMEN_MAXIMO, obligatorio=True)
    cedula = cedula_de(usuario_id)
    try:
        with transaction.atomic():
            actual = activo(usuario_id)
            if actual is not None:
                raise CasoActivoExiste(actual)
            ahora = timezone.now()
            numero = (CasoFraude.objects.aggregate(n=Max('numero'))['n'] or 0) + 1
            caso = CasoFraude.objects.create(
                numero=numero, usuario_id=usuario_id, numero_documento=cedula, origen=origen, resumen=resumen,
                abierto_por=actor_id, abierto_en=ahora, actualizado_en=ahora,
                restriccion=restricciones.vigente(usuario_id))
            caso.anomalias.add(*anomalias)
            _accion(caso, AccionCaso.Tipo.APERTURA, actor_id, roles, detalle=resumen)
            return caso
    except IntegrityError:
        actual = activo(usuario_id)
        if actual is None:
            raise
        raise CasoActivoExiste(actual) from None


def vincular(caso: CasoFraude, anomalia: Anomalia, actor_id=None, roles=()) -> bool:
    """Agrega la anomalía al caso. ``False`` si ya estaba."""
    if caso.anomalias.filter(id=anomalia.id).exists():
        return False
    caso.anomalias.add(anomalia)
    _accion(caso, AccionCaso.Tipo.ANOMALIA_VINCULADA, actor_id, roles, detalle=anomalia.explicacion,
            anomalia=anomalia)
    return True


def registrar_anomalia(anomalia: Anomalia) -> CasoFraude | None:
    """Lo llama el detector con cada anomalía nueva: la vincula al caso activo o abre uno."""
    caso = activo(anomalia.usuario_id)
    if caso is not None:
        vincular(caso, anomalia)
        return caso
    desde = anomalia.detectada_en - timedelta(days=settings.FRAUDE_DIAS_REINCIDENCIA)
    recientes = list(Anomalia.objects.filter(
        usuario_id=anomalia.usuario_id, detectada_en__gte=desde,
    ).exclude(casos__estado=Estado.DESCARTADO).order_by('detectada_en'))
    if anomalia.restriccion is None and len(recientes) < 2:
        return None
    if anomalia.restriccion is not None:
        razon = 'la regla restringió al usuario'
    else:
        razon = f'{len(recientes)} anomalías en {settings.FRAUDE_DIAS_REINCIDENCIA} días'
    resumen = f'Apertura automática ({razon}). Última: {anomalia.explicacion}'[:RESUMEN_MAXIMO]
    return abrir(anomalia.usuario_id, resumen, None, anomalias=recientes, origen=CasoFraude.Origen.AUTOMATICO)


def _confirmar(caso: CasoFraude, nota: str, actor_id) -> None:
    motivo = f'Fraude confirmado (caso {caso.numero}): {nota}'[:restricciones.MOTIVO_MAXIMO]
    caso.restriccion = restricciones.restringir_por_fraude(caso.usuario_id, motivo, actor_id)
    caso.anomalias.exclude(estado=Anomalia.Estado.CONFIRMADA).update(
        estado=Anomalia.Estado.CONFIRMADA, revisada_por=actor_id, revisada_en=timezone.now())


def _descartar(caso: CasoFraude, nota: str, actor_id, estado_anterior: str) -> None:
    restriccion = caso.restriccion
    if (estado_anterior == Estado.CONFIRMADO and restriccion is not None and restriccion.vigente
            and restriccion.origen == Restriccion.Origen.FRAUDE):
        restricciones.levantar(caso.usuario_id, f'Caso de fraude {caso.numero} descartado: {nota}'[
            :restricciones.MOTIVO_MAXIMO], actor_id)
    caso.anomalias.filter(estado__in=(Anomalia.Estado.NUEVA, Anomalia.Estado.EN_INVESTIGACION)).update(
        estado=Anomalia.Estado.DESCARTADA, revisada_por=actor_id, revisada_en=timezone.now())


def cambiar_estado(caso: CasoFraude, estado, nota, actor_id, roles=()) -> CasoFraude:
    """:raises DatosInvalidos: estado desconocido o falta la nota al cerrar.
    :raises TransicionInvalida: el estado no se alcanza desde el actual.
    :raises CasoActivoExiste: al reabrir, el usuario ya tiene otro caso activo."""
    if estado not in Estado.values:
        raise DatosInvalidos({'estado': f'uno de {", ".join(Estado.values)}'})
    nota = _texto(nota, 'nota', 5, NOTA_MAXIMA, obligatorio=estado in REQUIEREN_NOTA)
    with transaction.atomic():
        caso = CasoFraude.objects.select_for_update().get(id=caso.id)
        anterior = caso.estado
        if estado not in TRANSICIONES[anterior]:
            raise TransicionInvalida(f'De {anterior} no se puede pasar a {estado}.')
        if anterior == Estado.DESCARTADO:
            otro = activo(caso.usuario_id)
            if otro is not None:
                raise CasoActivoExiste(otro)
        caso.estado = estado
        caso.cerrado_en = timezone.now() if estado in REQUIEREN_NOTA else None
        if estado == Estado.CONFIRMADO:
            _confirmar(caso, nota, actor_id)
        elif estado == Estado.DESCARTADO:
            _descartar(caso, nota, actor_id, anterior)
        caso.save(update_fields=['estado', 'cerrado_en', 'restriccion'])
        _accion(caso, AccionCaso.Tipo.CAMBIO_ESTADO, actor_id, roles, detalle=nota, estado_anterior=anterior)
        return caso


def anotar(caso: CasoFraude, nota, actor_id, roles=()) -> AccionCaso:
    nota = _texto(nota, 'nota', 1, NOTA_MAXIMA, obligatorio=True)
    with transaction.atomic():
        return _accion(caso, AccionCaso.Tipo.NOTA, actor_id, roles, detalle=nota)

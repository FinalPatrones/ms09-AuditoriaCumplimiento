"""Reglas de anomalía como plugins parametrizables (S6-07, AUD-173, RF-20, RF-48).

Cada regla es una clase registrada con ``@registrar``: declara qué eventos la disparan,
sus parámetros (con valor por defecto y límites) y ``evaluar``, que mira la actividad
del usuario en ``actividad_operacion`` y devuelve un ``Hallazgo`` con la explicación
de por qué se marcó, o ``None``. Agregar una regla es agregar una clase; activarla,
desactivarla o cambiar sus umbrales es un ``PUT /admin/reglas-anomalia/{codigo}``.

Las ventanas se miden contra la fecha del evento (``ocurridoEn``), no contra el reloj:
reprocesar eventos viejos da el mismo resultado.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from django.db.models import Count, Max, Sum

from .models import ActividadOperacion

# Tipos de ``actividad_operacion``. Son los del evento, salvo ``SaldoActualizado``, que se
# guarda como ``DEPOSITO`` o ``RETIRO`` (los demás movimientos no se guardan), y
# ``OrdenCancelada``, que solo se guarda si la canceló el propio usuario (S7-08).
ORDEN_CREADA = 'OrdenCreada'
EJECUCIONES = ('OrdenEjecutada', 'OrdenEjecucionParcial')
CANCELACION_USUARIO = 'OrdenCancelada'
DEPOSITO = 'DEPOSITO'
RETIRO = 'RETIRO'


class ParametrosInvalidos(ValueError):
    def __init__(self, campos: dict[str, str]):
        super().__init__(', '.join(f'{k}: {v}' for k, v in campos.items()))
        self.campos = campos


@dataclass(frozen=True)
class Parametro:
    defecto: int | float | bool
    minimo: float | None = None
    maximo: float | None = None
    descripcion: str = ''

    def leer(self, valor):
        if isinstance(self.defecto, bool):
            if not isinstance(valor, bool):
                raise ValueError('debe ser true o false')
            return valor
        if isinstance(valor, bool) or not isinstance(valor, int | float):
            raise ValueError('debe ser un número')
        if isinstance(self.defecto, int) and not float(valor).is_integer():
            raise ValueError('debe ser un número entero')
        if (self.minimo is not None and valor < self.minimo) or (self.maximo is not None and valor > self.maximo):
            raise ValueError(f'entre {self.minimo:g} y {self.maximo:g}')
        return int(valor) if isinstance(self.defecto, int) else float(valor)

    def a_json(self) -> dict:
        return {'defecto': self.defecto, 'minimo': self.minimo, 'maximo': self.maximo, 'descripcion': self.descripcion}


@dataclass(frozen=True)
class Hallazgo:
    explicacion: str
    desde: datetime
    hasta: datetime
    metricas: dict = field(default_factory=dict)


# Comunes a toda regla: qué hacer cuando encuentra algo. ``restringir`` toma el defecto de
# cada regla (``restringe_por_defecto``).
DESCRIPCION_RESTRINGIR = 'Restringir las operaciones del usuario al detectarla.'
HORAS_RESTRICCION = Parametro(4, 2, 24, 'Duración de la restricción automática (2 a 24 h).')


class Regla(ABC):
    codigo = ''
    nombre = ''
    descripcion = ''
    tipos: tuple[str, ...] = ()
    parametros: dict[str, Parametro] = {}
    restringe_por_defecto = False

    def esquema(self) -> dict[str, Parametro]:
        return {
            **self.parametros,
            'restringir': Parametro(self.restringe_por_defecto, descripcion=DESCRIPCION_RESTRINGIR),
            'horas_restriccion': HORAS_RESTRICCION,
        }

    def defectos(self) -> dict:
        return {nombre: p.defecto for nombre, p in self.esquema().items()}

    def validar(self, valores: dict, base: dict | None = None) -> dict:
        """``base`` (o los defectos) con ``valores`` encima; error por campo desconocido o inválido."""
        if not isinstance(valores, dict):
            raise ParametrosInvalidos({'parametros': 'debe ser un objeto'})
        esquema, errores = self.esquema(), {}
        resultado = {**self.defectos(), **(base or {})}
        for nombre, valor in valores.items():
            if nombre not in esquema:
                errores[nombre] = 'parámetro desconocido'
                continue
            try:
                resultado[nombre] = esquema[nombre].leer(valor)
            except ValueError as exc:
                errores[nombre] = str(exc)
        if errores:
            raise ParametrosInvalidos(errores)
        return {nombre: resultado[nombre] for nombre in esquema}

    def ventana(self, momento: datetime, parametros: dict) -> tuple[datetime, datetime]:
        return momento - timedelta(minutes=parametros['ventana_minutos']), momento

    @abstractmethod
    def evaluar(self, usuario_id, momento: datetime, parametros: dict) -> Hallazgo | None:
        """``momento`` es el ``ocurridoEn`` del evento que disparó la evaluación."""


REGLAS: dict[str, Regla] = {}


def registrar(clase: type[Regla]) -> type[Regla]:
    REGLAS[clase.codigo] = clase()
    return clase


def _actividad(usuario_id, tipos, desde: datetime, hasta: datetime):
    return ActividadOperacion.objects.filter(
        usuario_id=usuario_id, tipo__in=tipos, ocurrido_en__gte=desde, ocurrido_en__lte=hasta)


def _dinero(valor: Decimal) -> str:
    return f'{valor:,.2f}'


@registrar
class RafagaOrdenes(Regla):
    """Muchas órdenes en poco tiempo (escenario 8 del enunciado: "una ráfaga de operaciones")."""

    codigo = 'RAFAGA_ORDENES'
    nombre = 'Ráfaga de órdenes'
    descripcion = 'Marca al usuario que crea demasiadas órdenes en una ventana corta.'
    tipos = (ORDEN_CREADA,)
    # Criterio de terminado de AUD-173: una ráfaga restringe al usuario.
    restringe_por_defecto = True
    parametros = {
        'ventana_minutos': Parametro(10, 1, 1440, 'Tamaño de la ventana en minutos.'),
        'max_ordenes': Parametro(10, 2, 1000, 'Órdenes en la ventana a partir de las cuales se marca.'),
    }

    def evaluar(self, usuario_id, momento, parametros):
        desde, hasta = self.ventana(momento, parametros)
        ordenes = _actividad(usuario_id, (ORDEN_CREADA,), desde, hasta).count()
        if ordenes < parametros['max_ordenes']:
            return None
        return Hallazgo(
            explicacion=(f'Creó {ordenes} órdenes en {parametros["ventana_minutos"]} minutos; '
                         f'el umbral es {parametros["max_ordenes"]}.'),
            desde=desde, hasta=hasta,
            metricas={'ordenes': ordenes, 'umbral': parametros['max_ordenes']},
        )


@registrar
class VolumenAtipico(Regla):
    """Monto ejecutado en una ventana muy por encima del promedio del propio usuario."""

    codigo = 'VOLUMEN_ATIPICO'
    nombre = 'Volumen atípico'
    descripcion = ('Marca al usuario cuyo monto ejecutado en la ventana supera varias veces su promedio '
                   'por ventana del historial reciente.')
    tipos = EJECUCIONES
    parametros = {
        'ventana_minutos': Parametro(60, 5, 1440, 'Tamaño de la ventana en minutos.'),
        'factor': Parametro(5.0, 1.5, 100, 'Veces el promedio por ventana a partir de las cuales se marca.'),
        'dias_historia': Parametro(30, 1, 365, 'Días de historial para calcular el promedio.'),
        'monto_minimo': Parametro(10000, 0, 1_000_000_000, 'Monto mínimo en la ventana (USD) para marcar.'),
    }

    def evaluar(self, usuario_id, momento, parametros):
        desde, hasta = self.ventana(momento, parametros)
        en_ventana = _actividad(usuario_id, EJECUCIONES, desde, hasta).aggregate(
            total=Sum('monto'))['total'] or Decimal(0)
        if en_ventana < Decimal(str(parametros['monto_minimo'])):
            return None
        inicio_historia = desde - timedelta(days=parametros['dias_historia'])
        historia = ActividadOperacion.objects.filter(
            usuario_id=usuario_id, tipo__in=EJECUCIONES, ocurrido_en__gte=inicio_historia, ocurrido_en__lt=desde,
        ).aggregate(total=Sum('monto'), n=Count('event_id'))
        ventanas = Decimal(parametros['dias_historia'] * 24 * 60) / Decimal(parametros['ventana_minutos'])
        promedio = (historia['total'] or Decimal(0)) / ventanas
        factor = Decimal(str(parametros['factor']))
        if promedio > 0 and en_ventana < factor * promedio:
            return None
        if promedio > 0:
            veces = en_ventana / promedio
            razon = (f'{veces:,.1f} veces su promedio por ventana de los últimos {parametros["dias_historia"]} días '
                     f'({_dinero(promedio)} USD); el umbral es {parametros["factor"]:g} veces')
        else:
            veces = None
            razon = f'sin operaciones ejecutadas en los {parametros["dias_historia"]} días anteriores'
        return Hallazgo(
            explicacion=(f'Ejecutó {_dinero(en_ventana)} USD en {parametros["ventana_minutos"]} minutos, {razon}.'),
            desde=desde, hasta=hasta,
            metricas={
                'montoVentana': str(en_ventana.quantize(Decimal('0.01'))),
                'promedioPorVentana': str(promedio.quantize(Decimal('0.01'))),
                'veces': float(round(veces, 2)) if veces is not None else None,
                'ejecucionesHistoria': historia['n'],
            },
        )


@registrar
class OrdenMontoElevado(Regla):
    """Una sola orden por un monto fuera de lo normal para un inversionista (S7-08, AUD-312)."""

    codigo = 'ORDEN_MONTO_ELEVADO'
    nombre = 'Orden de monto elevado'
    descripcion = 'Marca cada orden cuyo monto estimado supera el umbral, para revisarla.'
    tipos = (ORDEN_CREADA,)
    parametros = {
        'monto_maximo': Parametro(25000, 100, 1_000_000_000, 'Monto estimado (USD) a partir del cual se marca.'),
    }

    def ventana(self, momento, parametros):
        return momento, momento

    def evaluar(self, usuario_id, momento, parametros):
        monto = _actividad(usuario_id, (ORDEN_CREADA,), momento, momento).aggregate(
            maximo=Max('monto'))['maximo']
        umbral = Decimal(str(parametros['monto_maximo']))
        if monto is None or monto < umbral:
            return None
        return Hallazgo(
            explicacion=f'Creó una orden por {_dinero(monto)} USD; el umbral es {_dinero(umbral)} USD.',
            desde=momento, hasta=momento,
            metricas={'monto': str(monto.quantize(Decimal('0.01'))), 'umbral': str(umbral)},
        )


@registrar
class CancelacionesMasivas(Regla):
    """Muchas órdenes canceladas por el usuario en poco tiempo: patrón de *spoofing* o
    *layering* (órdenes que no se piensan ejecutar, para mover el precio) (S7-08)."""

    codigo = 'CANCELACIONES_MASIVAS'
    nombre = 'Cancelaciones masivas'
    descripcion = ('Marca al usuario que cancela muchas órdenes en una ventana corta '
                   '(posible manipulación con órdenes que no piensa ejecutar).')
    tipos = (CANCELACION_USUARIO,)
    parametros = {
        'ventana_minutos': Parametro(30, 1, 1440, 'Tamaño de la ventana en minutos.'),
        'max_cancelaciones': Parametro(5, 2, 1000, 'Cancelaciones en la ventana a partir de las cuales se marca.'),
    }

    def evaluar(self, usuario_id, momento, parametros):
        desde, hasta = self.ventana(momento, parametros)
        canceladas = _actividad(usuario_id, (CANCELACION_USUARIO,), desde, hasta).count()
        if canceladas < parametros['max_cancelaciones']:
            return None
        creadas = _actividad(usuario_id, (ORDEN_CREADA,), desde, hasta).count()
        return Hallazgo(
            explicacion=(f'Canceló {canceladas} órdenes en {parametros["ventana_minutos"]} minutos '
                         f'(creó {creadas} en la misma ventana); el umbral es {parametros["max_cancelaciones"]}.'),
            desde=desde, hasta=hasta,
            metricas={'canceladas': canceladas, 'creadas': creadas, 'umbral': parametros['max_cancelaciones']},
        )


@registrar
class RetiroTrasDeposito(Regla):
    """Deposita y retira casi todo en poco tiempo sin operar: señal típica de lavado (el
    dinero solo "pasa" por la cuenta) (S7-08)."""

    codigo = 'RETIRO_TRAS_DEPOSITO'
    nombre = 'Retiro tras depósito sin operar'
    descripcion = ('Marca al usuario que retira la mayor parte de lo que depositó en la ventana '
                   'sin haber operado con ese dinero.')
    tipos = (RETIRO,)
    parametros = {
        'ventana_minutos': Parametro(1440, 10, 10080, 'Tamaño de la ventana en minutos (1440 = un día).'),
        'porcentaje_retirado': Parametro(80, 10, 100, 'Porcentaje de lo depositado que, retirado, marca.'),
        'porcentaje_operado': Parametro(20, 0, 100, 'Si ejecutó órdenes por más de este porcentaje, no marca.'),
        'monto_minimo': Parametro(1000, 0, 1_000_000_000, 'Depósitos mínimos en la ventana (USD) para marcar.'),
    }

    def evaluar(self, usuario_id, momento, parametros):
        desde, hasta = self.ventana(momento, parametros)

        def total(tipos):
            return _actividad(usuario_id, tipos, desde, hasta).aggregate(t=Sum('monto'))['t'] or Decimal(0)

        depositado, retirado, operado = total((DEPOSITO,)), total((RETIRO,)), total(EJECUCIONES)
        if depositado <= 0 or depositado < Decimal(str(parametros['monto_minimo'])):
            return None
        pct_retirado = retirado * 100 / depositado
        pct_operado = operado * 100 / depositado
        if pct_retirado < parametros['porcentaje_retirado'] or pct_operado > parametros['porcentaje_operado']:
            return None
        return Hallazgo(
            explicacion=(f'Depositó {_dinero(depositado)} USD y retiró {_dinero(retirado)} USD '
                         f'({pct_retirado:,.0f} %) en {parametros["ventana_minutos"]} minutos; '
                         f'solo operó {_dinero(operado)} USD ({pct_operado:,.0f} %).'),
            desde=desde, hasta=hasta,
            metricas={
                'depositado': str(depositado.quantize(Decimal('0.01'))),
                'retirado': str(retirado.quantize(Decimal('0.01'))),
                'operado': str(operado.quantize(Decimal('0.01'))),
                'porcentajeRetirado': float(round(pct_retirado, 1)),
                'porcentajeOperado': float(round(pct_operado, 1)),
            },
        )

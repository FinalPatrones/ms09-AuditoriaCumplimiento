# ms09 — Auditoría y Cumplimiento

Microservicio de **Acciones UD**, plataforma web de day trading del proyecto final de *Diseño Arquitectural de Software y Patrones* (Universidad Distrital).

| Campo | Valor |
|---|---|
| ID | ms09 |
| Dominio | Transparencia |
| Lenguaje / framework | Python · Django |
| Almacenamiento | db06 Elasticsearch (`auditoria-*`) · db01 PostgreSQL (`bd_cumplimiento`) |
| Contratos | [contratos.md](contratos.md) (borrador) |
| Estado | Esqueleto del framework inicializado; sin lógica de negocio |

## Qué hace

Mantiene el **registro inmutable** de todo lo que ocurre en el negocio, la **trazabilidad completa** de cada orden y la **detección de comportamientos** que requieren revisión regulatoria.

- Consumo de todos los eventos de negocio y almacenamiento append-only en Elasticsearch.
- Encadenamiento por hash: cada registro incluye el hash del anterior para evidenciar cualquier manipulación.
- Trazabilidad de cada orden: quién la creó, quién la validó, qué comisionista la firmó, cuándo se envió al mercado, cómo se ejecutó y bajo qué condiciones de mercado.
- Búsqueda con filtros por usuario, periodo, activo, tipo de evento y estado.
- Reporte de auditoría: resumen de actividad, comparación con el promedio de la plataforma y operaciones anómalas.
- Motor de reglas de anomalías como plugins: spoofing, wash trading y volumen atípico en ventana corta.
- Alerta al área de cumplimiento y restricción automática del usuario (`UsuarioRestringido`).
- Gestión de investigaciones: abrir, documentar, cerrar y levantar la restricción.

## Para qué lo hace

Una plataforma de inversión debe poder demostrar ante un regulador qué pasó con cada orden y detectar manipulación de mercado. Esa evidencia no puede depender de los servicios transaccionales, que modifican sus datos, ni de los logs técnicos, que se rotan. ms09 construye un **registro aparte, de solo inserción y verificable**, que soporta el no repudio, y le da al área legal y de cumplimiento las herramientas para investigar y restringir usuarios.

## Cómo lo hace

**Stack previsto**

- Django para la API, los roles de legal/cumplimiento y la gestión de investigaciones (en `bd_cumplimiento`).
- Cliente oficial de Elasticsearch (`elasticsearch-py`) para los índices `auditoria-*`.
- pandas y NumPy para comparar a un usuario contra el promedio en ventanas de tiempo; scikit-learn queda disponible si se pasa de reglas a modelos.
- Consumidor de RabbitMQ en el vhost `/soporte`.

**Registro encadenado:** cada evento se guarda como documento nuevo (nunca se actualiza ni se borra) con `hash = H(contenido + hash_anterior)`. Una manipulación rompe la cadena y es detectable.

**Reglas como plugins:** cada regla de anomalía es un módulo independiente que se registra en el motor y se parametriza desde `/admin/reglas-anomalia`. Una regla nueva se agrega sin tocar el núcleo.

**Consistencia eventual aceptada:** la auditoría nunca frena una transacción; el registro ocurre milisegundos después del evento.

**División de trabajo con ms14:** ms09 analiza el **comportamiento de negocio** (eventos); ms14 procesa los **logs técnicos**.

**Datos**

| Almacén | Contenido |
|---|---|
| db06 · `auditoria-*` | eventos de negocio append-only con encadenamiento por hash |
| db01 · `bd_cumplimiento` | investigaciones, parámetros de reglas, outbox |

**Eventos**

- Publica: `AnomaliaDetectada`, `UsuarioRestringido`, `RestriccionLevantada`.
- Consume: todos los eventos de negocio (vhost `/soporte`).

**Principios de diseño**

| Principio | Qué facilita |
|---|---|
| Inmutabilidad (append-only) | Nada se edita ni se borra: es la evidencia del no repudio. |
| Separación de funciones | Legal y cumplimiento consultan e investigan, pero no modifican el registro. |
| Abierto/cerrado (reglas como plugins) | Nuevas reglas sin tocar el núcleo. |
| Consistencia eventual aceptada | La auditoría no frena las transacciones. |
| Mínimo privilegio | Solo el rol legal ve trazas completas con datos personales. |

## Pendientes

- **PV-07:** tiempo de retención legal del histórico.

## Ejecución local

Esqueleto generado con `django-admin startproject config .` (Django 6.1.2) y la app `auditoria`.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py test        # pruebas
python manage.py runserver   # levanta el servicio en http://localhost:8000
```

Requiere Python 3.12 o superior. Por ahora usa SQLite; la conexión a db01 (PostgreSQL) se configura al implementar.

## Referencias

- Catálogo de arquitectura, sección 5.2.
- [contratos.md](contratos.md)

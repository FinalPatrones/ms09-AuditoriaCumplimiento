# ms09 — Auditoría y Cumplimiento

Microservicio de **Acciones UD**, plataforma web de day trading del proyecto final de *Diseño Arquitectural de Software y Patrones* (Universidad Distrital).

| Campo | Valor |
|---|---|
| ID | ms09 |
| Dominio | Transparencia |
| Lenguaje / framework | Python · Django |
| Almacenamiento | db06 Elasticsearch (`auditoria-*`) · db01 PostgreSQL (`bd_cumplimiento`) |
| Contratos | [contratos.md](contratos.md) (borrador) |
| Estado | Registro inmutable de eventos en db06 con encadenamiento por hash y su verificación (S5-03, 10 nov). Restricción manual y su levantamiento, publicados en `/critico` con outbox (S5-16, 12 nov). Filtros y traza de orden (S6-06, 14 nov). Restricción de datos sensibles en auditoría: solo se expone la cédula (S7-06, 25 nov). Pendiente: reglas de anomalías (S6-07) e investigaciones |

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

**Registro encadenado (S5-03, implementado):** cada evento se guarda como documento nuevo (nunca se actualiza ni se borra) con `hash = SHA-256(json_canonico(contenido) + hash_anterior)`. Una manipulación rompe la cadena y es detectable. Detalle en [Registro de auditoría](#registro-de-auditoría-s5-03).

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
| Mínimo privilegio | El rol decide quién consulta la auditoría; de los datos personales del usuario la API solo expone la cédula (S7-06). |
| Minimización de datos (S7-06) | La consulta de auditoría expone solo la cédula del usuario; el resto de PII y los secretos se ocultan por diseño, para todos los roles. |

## Pendientes

- **PV-07:** tiempo de retención legal del histórico.

## Registro de auditoría (S5-03)

```
inf02 /soporte ── ms09.eventos (binding #) ──▶ ms09-consumidor ──create──▶ db06 auditoria-AAAA.MM
                                                                              │
     frontend UI-OFC-02 ◀── GET /auditoria/eventos · /auditoria/cadena/verificacion ── ms09 (web)
```

- **Consumidor** (`python manage.py consumir_eventos`, contenedor `ms09-consumidor` en inf04): lee todos los eventos de negocio de `/soporte` (los de `/critico` llegan por el Shovel). Hace `ack` solo después de que Elasticsearch confirmó la escritura. Sobre inválido o documento rechazado por el mapeo → DLQ; db06 caída → se reencola y se reintenta. Prefetch 1 para registrar en el orden de la cola. **Un solo consumidor**: es el único escritor de la cadena.
- **Documento** (`_id` = `eventId`, índice mensual por `ocurridoEn`): `secuencia`, `eventId`, `tipo`, `productor`, `version`, `ocurridoEn`, `registradoEn`, `usuarioId`, `ordenId`, `ticker`, `evento` (el JSON original, sin indexar), `hashAnterior` y `hash`.
- **Cadena** ([auditoria/cadena.py](auditoria/cadena.py), se revisa a mano): `hash = SHA-256(json_canonico(registro sin hash ni hashAnterior) + hashAnterior)`; el primero cuelga de 64 ceros. `json_canonico` ordena las claves, no deja espacios y escribe UTF-8.
- **Sin duplicados:** el `_id` es el `eventId` y se escribe con `create` (409 si ya existe). Reprocesar un evento no escribe nada. Si un timeout deja la duda de si se guardó, la cabeza de la cadena se relee de db06 antes del siguiente evento, así nunca se bifurca.
- **Append-only en dos niveles:** el código no tiene update ni delete, y el usuario `ms09` de db06 solo tiene el privilegio `create_doc` (rol `bases_datos` de inf05).
- **Mapeo antes de cargar datos:** el consumidor instala la plantilla `auditoria-plantilla` (`dynamic: strict`, 1 shard, 0 réplicas) al arrancar.
- **Verificación:** recorre por `secuencia` y se detiene en la primera ruptura: `SECUENCIA_FALTANTE` (registro borrado), `SECUENCIA_REPETIDA`, `ENLACE_ROTO` (se reescribió uno anterior), `HASH_ALTERADO` (se editó este) o `REGISTRO_INVALIDO`. Disponible en la API y en consola: `python manage.py verificar_cadena` (sale con 1 si está rota).

### API (`OFICIAL_CUMPLIMIENTO` o `ADMINISTRADOR`; inf01 entrega `X-Usuario-Id` y `X-Usuario-Roles`)

| Método | Ruta interna | Pública | Respuesta |
|---|---|---|---|
| GET | `/auditoria/eventos?limite=50&antes=<secuencia>` | `/api/auditoria/eventos` | `{eventos, siguiente, datosCompletos, datoPersonalVisible}` del más reciente al más antiguo; `limite` de 1 a 200. |
| GET | `/auditoria/ordenes/{id}/traza` | `/api/auditoria/ordenes/{id}/traza` | trazabilidad completa de una orden; 404 `ORDEN_SIN_EVENTOS`. |
| GET | `/auditoria/cadena/verificacion` | `/api/auditoria/cadena/verificacion` | `{integra, revisados, ultimaSecuencia, ultimoHash, ruptura, verificadoEn}`; `ruptura` es `{secuencia, eventId, motivo}` o `null`. |

401 sin sesión, 403 con otro rol, 400 con parámetros inválidos, 503 si db06 no responde. La pantalla es UI-OFC-02 (`/cumplimiento/busqueda` del frontend).

### Restricción de datos sensibles en auditoría (S7-06)

La consulta de auditoría debe permitir identificar al usuario de cada operación, pero sin exponer información personal innecesaria. Por eso, de los endpoints de consulta (`/auditoria/eventos` y `/auditoria/ordenes/{id}/traza`) **el único dato personal del usuario que sale es la cédula** (su número de documento de identidad, `numeroDocumento`). Todo lo demás —contraseñas, tokens, correos, teléfonos, direcciones, nombres, fecha de nacimiento, IP, cuentas bancarias…— se reemplaza por `"***"`.

- **Aplica a todos los roles.** A diferencia de S6-06 (donde el oficial de cumplimiento veía los eventos completos y solo el administrador los recibía enmascarados), ahora el contrato es el mismo para `OFICIAL_CUMPLIMIENTO` y `ADMINISTRADOR`: solo la cédula. El control por rol (RBAC) se mantiene en la vista y decide **quién** consulta, no **qué** datos personales ve.
- **Por diseño, no por ocultamiento visual.** La restricción se hace en el backend (`auditoria/privacidad.py`, `sanitizar`): se recorre el registro proyectado y el payload `evento` serializado a cualquier profundidad. El frontend recibe el contrato ya restringido, así que no depende de esconder columnas.
- **Lista blanca + lista negra.** La cédula (`cedula`, `numeroDocumento`, `numeroIdentificacion`, `documentoIdentidad`) es el único campo personal que pasa; el resto de PII conocida se oculta, y como salvaguarda se ocultan por subcadena las familias de secretos (`contrasena`/`password`, `token`, `clave`/`secret`, `apiKey`, `authorization`, `otp`…). `identificacion` es un contenedor: se desciende en él para dejar visible solo la cédula y ocultar `tipoDocumento`, países, etc.
- **No toca el registro histórico.** db06 guarda el evento original intacto; se sanitiza solo la **copia** que sale por la API. El hash sigue siendo el del documento original, así que la verificación de la cadena no cambia.
- **Compatibilidad.** La respuesta conserva `datosCompletos` (ahora siempre `false`, porque los datos personales están restringidos para todos) y añade `datoPersonalVisible: "cedula"`. La trazabilidad (timestamps, acción, recurso, estado, correlaciones, hashes) queda intacta.

**De dónde sale la cédula.** El evento `UsuarioRegistrado` **no** trae el documento: por minimización de datos, ms01 guarda la cédula cifrada (AES-GCM) y no la publica en el bus. Para poder identificar al usuario por su cédula, ms09 la pide **bajo demanda** a ms01 por la red backend:

```
GET http://ms01:8080/interno/usuarios/{usuarioId}/datos-broker  →  identidad.numeroDocumento (descifrado)
```

- Ese endpoint interno solo existe en la red backend (inf01 responde 404 a `/interno/`) y no lleva JWT. ms09 toma `numeroDocumento` y `tipoDocumento` e ignora el resto.
- La resolución está en [`auditoria/identidad_ms01.py`](auditoria/identidad_ms01.py) (`ResolutorCedulas`), que **cachea por `usuarioId` durante la petición** (una lista de 50 eventos de 3 usuarios hace 3 llamadas) y reutiliza una sola conexión HTTP.
- Es un enriquecimiento **opcional y tolerante a fallos**: si ms01 no responde, tarda, da 404 o el usuario no tiene datos de bróker, el campo `cedula` simplemente no aparece y la auditoría se muestra igual (nunca 5xx por culpa de ms01). La cédula se añade a cada registro en el campo `cedula` (`{numeroDocumento, tipoDocumento}`) y, en la traza, también en `orden.cedula`.
- Se configura con `MS01_URL` (por defecto `http://ms01:8080`) y `MS01_TIMEOUT_SEGUNDOS` (por defecto `3`). El cuerpo de la respuesta de ms01 nunca se registra en los logs.
- **No se modificó ms01** ni el contrato de sus eventos: la cédula sigue sin viajar por el bus (minimización de datos intacta); solo ms09, con el rol legal, la consulta al mostrar la auditoría.

Las pruebas de verificación de esta restricción se ejecutaron contra el servidor `ubuntu@172.195.105.49` por SSH, de forma no destructiva: **no se modificó ni creó nada en el servidor** (solo consultas de lectura a los endpoints de auditoría a través de inf01). El script `pruebas/restriccion_datos_sensibles.sh` inicia sesión como oficial de cumplimiento y como administrador, consulta `/api/auditoria/eventos` y comprueba que `datosCompletos` es `false`, que `datoPersonalVisible` es `cedula`, y que ningún dato personal distinto de la cédula viaja en claro (el `evento` real trae, por ejemplo, `direccion` como `"***"`). Las credenciales se pasan por variables de entorno; el script no las guarda.

### Prueba de integridad a mano

Hacerla en un entorno de prueba: en producción la cadena queda rota para siempre (es justamente la evidencia).

```bash
# 1. Editar un registro con el superusuario elastic (ms09 no puede):
curl -u elastic:$ELASTIC_PASSWORD 'localhost:9200/auditoria-*/_search?size=1&sort=secuencia:desc&pretty'
curl -u elastic:$ELASTIC_PASSWORD -X POST 'localhost:9200/auditoria-2026.11/_update/<eventId>' \
  -H 'Content-Type: application/json' -d '{"doc": {"tipo": "OrdenCancelada"}}'
# 2. Verificar en el frontend ("Verificar cadena") o en consola:
python manage.py verificar_cadena   # Cadena rota en la secuencia N (…): HASH_ALTERADO
```

## Restricción de usuarios (S5-16)

```
frontend (Administración → Usuarios) ── POST /api/cumplimiento/usuarios/{id}/restringir · /levantar-restriccion
        │
        ▼
ms09 (web) ── misma transacción ──▶ db01 bd_cumplimiento: restriccion + outbox
                                            │
ms09-publicador (publicar_outbox) ◀─────────┘
        │ acciones.eventos /critico (confirms, message_id = eventId)
        ├──▶ ms01.eventos ─▶ ms01: ACTIVO ⇄ OPERACIONES_RESTRINGIDAS (inbox), revoca tokens, publica UsuarioEstadoCambiado
        ├──▶ ms04.eventos ─▶ ms04
        └──▶ Shovel ─▶ /soporte ─▶ ms08, ms09.eventos (auditoría)
siguiente token con estado=OPERACIONES_RESTRINGIDAS ─▶ ms04 responde 403 SIN_PERMISO al crear órdenes
```

- **Restricción** (tabla `restriccion`): de 2 a 24 horas (acta de la reunión 3). Al vencer no se levanta sola: queda `vencida` hasta que el administrador (o el oficial de cumplimiento) la levanta. Solo puede haber una vigente por usuario.
- **Publicador** (`python manage.py publicar_outbox`, contenedor `ms09-publicador` en inf04): publica en `/critico` con publisher confirms y marca la fila después del confirm. Entrega *al menos una vez*: un duplicado lo descarta el inbox de ms01.
- **Prueba del inbox**: `python manage.py reenviar_evento <eventId>` vuelve a publicar un evento con el mismo `eventId`.
- **De punta a punta**: `pruebas/restriccion_punta_a_punta.sh` (instrucciones en el apunte `docs/apuntes/2026-11-12-publicar-restriccion.md`).

## Ejecución local

Django 6.1.2, Python 3.12 o superior. La API necesita Elasticsearch 9 (db06); el consumidor además RabbitMQ (inf02, vhost `/soporte`, cola `ms09.eventos`).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
make calidad    # compileall + Ruff + Pylint + pruebas con cobertura >= 80 %

# Elasticsearch temporal y prueba de integración contra él
docker run -d --rm --name es-ms09 -p 127.0.0.1:9201:9200 -e discovery.type=single-node \
  -e xpack.security.enabled=false -e ES_JAVA_OPTS="-Xms256m -Xmx256m" \
  docker.elastic.co/elasticsearch/elasticsearch:9.5.5
ELASTICSEARCH_URL_PRUEBAS=http://localhost:9201 python manage.py test auditoria.tests.test_elasticsearch_real

ELASTICSEARCH_URL=http://localhost:9201 python manage.py runserver   # API en http://localhost:8000
ELASTICSEARCH_URL=http://localhost:9201 RABBITMQ_PASSWORD=... python manage.py consumir_eventos
python manage.py migrate                                   # restricciones y outbox (SQLite sin DATABASE_URL)
RABBITMQ_PASSWORD=... python manage.py publicar_outbox      # publica en /critico
```

| Variable | Por defecto | Uso |
|---|---|---|
| `ELASTICSEARCH_URL`, `ELASTICSEARCH_USER`, `ELASTICSEARCH_PASSWORD` | `http://localhost:9200`, vacío, vacío | db06. En la VPS llegan en `ms09.datos.env` (rol `bases_datos` de inf05). |
| `ELASTICSEARCH_TIMEOUT_SEGUNDOS` | `10` | Tiempo máximo por petición a db06. |
| `AUDITORIA_PREFIJO_INDICE` | `auditoria` | Índices `auditoria-AAAA.MM`. |
| `MS01_URL` | `http://ms01:8080` | Identidad: resolver la cédula del usuario en la auditoría (`/interno/usuarios/{id}/datos-broker`, red backend). En la VPS llega en `ms09.datos.env`. |
| `MS01_TIMEOUT_SEGUNDOS` | `3` | Tiempo máximo por petición a ms01 al resolver la cédula. Si se agota, la auditoría se muestra sin la cédula. |
| `RABBITMQ_URL_SOPORTE` | se arma con `RABBITMQ_HOST`, `RABBITMQ_USER`, `RABBITMQ_PASSWORD` | inf02, vhost `/soporte`. |
| `RABBITMQ_COLA`, `RABBITMQ_PREFETCH` | `ms09.eventos`, `1` | Cola y prefetch del consumidor (dejar en 1: orden de la cadena). |
| `RABBITMQ_URL_CRITICO` | se arma con `RABBITMQ_HOST`, `RABBITMQ_USER`, `RABBITMQ_PASSWORD` | inf02, vhost `/critico`: publicador del outbox. En la VPS llega en `ms09.datos.env`. |
| `DATABASE_URL` | SQLite `db.sqlite3` | db01 `bd_cumplimiento` (restricciones y outbox). En la VPS llega en `ms09.datos.env`. |
| `MS09_MIGRAR` | `0` | `1` aplica las migraciones al arrancar (solo el web, en inf04). |
| `MS09_OUTBOX_LOTE`, `MS09_OUTBOX_INTERVALO` | `100`, `1` | Eventos por ciclo y espera en segundos cuando no hay pendientes. |

La base relacional es `bd_cumplimiento` (db01): por ahora guarda las restricciones y el outbox. Las investigaciones y las reglas llegan en S6.

## Referencias

- Catálogo de arquitectura, sección 5.2.
- [contratos.md](contratos.md)

## Licencia

Software propietario. © 2026 Daniel Mateo Ballesteros Molina, Carlos Alberto Barriga Gamez, Laura Culma y Alejandro Nuñez. Todos los derechos reservados.

No se permite usar, copiar, modificar, distribuir ni desplegar este código sin autorización escrita de los titulares. El docente y los evaluadores de la Universidad Distrital pueden consultarlo y ejecutarlo para revisarlo y calificarlo. Las dependencias de terceros conservan sus propias licencias. Las condiciones completas están en [`LICENSE`](LICENSE).

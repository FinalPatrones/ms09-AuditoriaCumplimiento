# Contratos — ms09 Auditoría y Cumplimiento

> **Estado: borrador.** Solo se enuncian los endpoints y eventos que debe tener el servicio. Los esquemas de petición y respuesta, los códigos de error y el versionado se definirán durante el desarrollo.

**Convenciones de rutas**

- Las rutas públicas se exponen como `/api/<ruta>` a través de inf01 (Nginx) y requieren el JWT emitido por ms01.

## Endpoints REST

| Método | Ruta | Acceso | Descripción |
|---|---|---|---|
| GET | `/auditoria/eventos?limite&antes&usuario&orden&ticker&tipo&estado&desde&hasta` | JWT · `OFICIAL_CUMPLIMIENTO` o `ADMINISTRADOR` | **Implementado (S5-03, filtros S6-06; S7-06 restringe los datos personales a la cédula):** registros del más reciente al más antiguo, paginados con `search_after` sobre la secuencia. |
| GET | `/auditoria/cadena/verificacion` | JWT · `OFICIAL_CUMPLIMIENTO` o `ADMINISTRADOR` | **Implementado (S5-03):** verifica el encadenamiento por hash de todo el registro. |
| GET | `/auditoria/ordenes/{id}/traza` | JWT · `OFICIAL_CUMPLIMIENTO` o `ADMINISTRADOR` | **Implementado (S6-06; S7-06 restringe los datos personales a la cédula):** trazabilidad completa de una orden con sus condiciones de mercado. |
| GET | `/auditoria/usuarios/{id}/actividad?dias=30` | JWT · legal/cumplimiento | Actividad del usuario y métricas frente al promedio. |
| POST | `/auditoria/reportes` | JWT · legal/cumplimiento | Genera un reporte de auditoría. |
| GET | `/auditoria/reportes/{id}` | JWT · legal/cumplimiento | Descarga el reporte. |
| GET | `/cumplimiento/alertas` | JWT · legal/cumplimiento | Anomalías detectadas. |
| POST, PATCH | `/cumplimiento/investigaciones` | JWT · legal/cumplimiento | Abre o actualiza una investigación. |
| GET | `/cumplimiento/usuarios/{id}/restriccion` | JWT · `ADMINISTRADOR` u `OFICIAL_CUMPLIMIENTO` | **Implementado (S5-16):** restricción vigente; 404 `SIN_RESTRICCION`. |
| POST | `/cumplimiento/usuarios/{id}/restringir` | JWT · `ADMINISTRADOR` u `OFICIAL_CUMPLIMIENTO` | **Implementado (S5-16):** restricción manual de 2 a 24 h; publica `UsuarioRestringido`. |
| POST | `/cumplimiento/usuarios/{id}/levantar-restriccion` | JWT · `ADMINISTRADOR` u `OFICIAL_CUMPLIMIENTO` | **Implementado (S5-16):** levanta la restricción; publica `RestriccionLevantada`. |
| GET, PUT | `/admin/reglas-anomalia` | JWT · administrador | Activa y parametriza las reglas. |

## Eventos publicados (RabbitMQ, con outbox)

| Evento | Canal | Consumidores |
|---|---|---|
| `AnomaliaDetectada` | `/soporte` | ms08 |
| `UsuarioRestringido` | `/critico` → `/soporte` | ms01, ms04, ms08 |
| `RestriccionLevantada` | `/critico` → `/soporte` | ms01, ms04, ms08 |

> **Decisión (S5-16, 12-nov): ms09 publica directo en `/critico`** con su usuario `ms09` de inf02, que ya tiene permiso de escritura en `acciones.eventos` de ese vhost (`RABBITMQ_URL_CRITICO`). El Shovel `critico-a-soporte` los copia a `/soporte` para ms08 y para el propio registro de auditoría. Se descartó un Shovel inverso `/soporte` → `/critico` porque, con el Shovel actual (`#`), los eventos darían la vuelta en bucle. Detalle en `docs/apuntes/2026-11-12-publicar-restriccion.md`.

### Auditoría: filtros y traza de una orden (S6-06, AUD-172)

**Acceso.** Consultan el oficial de cumplimiento (rol legal) y el administrador (soporte operativo). Otro rol: 403.

**Datos personales (S7-06).** De los datos personales del usuario, la respuesta solo expone la **cédula** (`numeroDocumento`); el resto (nombres, correo, teléfono, tipo de documento, dirección, fecha de nacimiento, países, IP…) y cualquier secreto (contraseñas, tokens, claves) llegan como `"***"`, tanto en los campos estructurados como dentro de `evento`, a cualquier profundidad. Los identificadores internos (`usuarioId`, `ordenId`, `eventId`, `actorId`) se conservan para la trazabilidad. Esta restricción aplica **a todos los roles** (el oficial de cumplimiento también); el rol solo decide el acceso. Toda respuesta trae `datosCompletos` (siempre `false`) y `datoPersonalVisible: "cedula"`.

La cédula no viaja por los eventos: ms09 la resuelve bajo demanda contra ms01 (`GET /interno/usuarios/{id}/datos-broker`, red backend) por el `usuarioId` del registro y la agrega en un campo propio `cedula` de cada evento (y en `orden.cedula` de la traza): `"cedula": { "numeroDocumento": "1012345678", "tipoDocumento": "CC" }`. Si ms01 no responde, el campo `cedula` se omite y la auditoría se entrega igual (nunca falla por esa dependencia). Es un enriquecimiento tolerante a fallos; no modifica el contrato de los eventos de ms01.

**`GET /auditoria/eventos`**: filtros opcionales y combinables (AND):

| Parámetro | Formato | Filtra por |
|---|---|---|
| `usuario` | UUID | `usuarioId` del evento |
| `orden` | UUID | `ordenId` |
| `ticker` | `AAPL`, `BRK.B` (se pasa a mayúsculas) | activo |
| `tipo` | uno o varios separados por coma (máx. 10) | tipo de evento (`OrdenCreada,OrdenEjecutada`) |
| `estado` | `EJECUTADA`, `EN_REVISION`… | estado de la orden que deja el evento: `estadoNuevo` de `OrdenEstadoCambiado` o el implícito del tipo (`OrdenEjecutada` → `EJECUTADA`, `OrdenCancelada` por `VENCIMIENTO` → `EXPIRADA`…) |
| `desde`, `hasta` | `AAAA-MM-DD` o ISO 8601 con zona | `ocurridoEn`; `desde` incluido, `hasta` excluido (con solo fecha, `hasta` incluye todo ese día) |
| `limite`, `antes` | 1–200; secuencia | página; `siguiente` es el `antes` de la página siguiente |

400 `PARAMETRO_INVALIDO` con `campos` (qué filtro está mal y por qué).

`estado` y el mercado no están indexados (`evento` se guarda con `enabled: false` para conservarlo idéntico): se leen del `_source` con *runtime fields* en la consulta, así que no cambia el mapeo estricto de los índices `auditoria-*` existentes.

**`GET /auditoria/ordenes/{id}/traza`**: 404 `ORDEN_SIN_EVENTOS` si no hay registros de esa orden.

```json
{ "orden": { "ordenId": "uuid", "usuarioId": "uuid", "ticker": "AAPL", "lado": "COMPRA", "tipoOrden": "MARKET",
             "cantidad": "5", "moneda": "USD", "mercadoCodigo": "NASDAQ" },
  "estadoActual": "EJECUTADA", "finalizada": true,
  "hitos": { "creacion": true, "validacion": true, "envio": true, "ejecucion": true },
  "desde": "2026-11-10T15:00:00Z", "hasta": "2026-11-10T15:32:00Z",
  "etapas": [ { "etapa": "CREACION", "tipo": "OrdenCreada", "ocurridoEn": "…", "secuencia": 8, "eventId": "uuid",
                "productor": "ms04", "estado": "PENDIENTE", "hash": "…",
                "detalle": { "actor": "USUARIO", "motivo": "…" },
                "mercado": { "mercadoCodigo": "NASDAQ", "encolada": true, "montoEstimado": "1150.00" } } ],
  "condicionesMercado": [ { "tipo": "MercadoAbierto", "ocurridoEn": "…", "secuencia": 20,
                            "detalle": { "mercadoCodigo": "NASDAQ" } } ],
  "eventos": [ "…registros de la orden, como en /auditoria/eventos (solo la cédula; el resto PII como ***)…" ],
  "datosCompletos": false, "datoPersonalVisible": "cedula" }
```

- `etapa`: `CREACION`, `VALIDACION` (confirmación y reserva: `PENDIENTE`, firma del comisionista), `ENVIO`, `EJECUCION` (parcial o total), `REVISION`, `RECHAZO`, `CANCELACION` (incluye vencida) u `OTRO`. Se ordenan por `ocurridoEn` y, a igual fecha, por etapa (la confirmación y la creación salen de la misma transacción de ms04 y pueden encadenarse al revés).
- `mercado` de cada etapa: lo que trae el evento (encolada con el mercado cerrado, precios límite y stop, monto estimado, precio y cantidades de ejecución).
- `condicionesMercado`: aperturas, cierres y cambios de horario del mercado de la orden entre su primer y su último evento.

### Restricción (S5-16)

**`POST /cumplimiento/usuarios/{id}/restringir`** `{ "motivo": "5 a 300 caracteres", "horas": 2..24 }`

- 201: la restricción (ver abajo). Su `UsuarioRestringido` queda en el outbox; ms01 cambia el estado en ~1 s y el cambio se ve en el siguiente token.
- 400 `DATOS_INVALIDOS` con `campos`, o `CUERPO_INVALIDO` · 401 · 403 · 409 `YA_RESTRINGIDO` con la `restriccion` vigente.

**`POST /cumplimiento/usuarios/{id}/levantar-restriccion`** `{ "motivo": "opcional, 5 a 300" }`

- 200 `{ usuarioId, eventId, levantadaEn, restriccion }`. `restriccion` es la que se cerró, o `null` si ms09 no tenía una vigente (por ejemplo, si la puso el administrador directo en ms01). El evento se publica de todas formas.
- 400 · 401 · 403.

**`GET /cumplimiento/usuarios/{id}/restriccion`**: 200 con la restricción vigente · 404 `SIN_RESTRICCION`.

```json
{ "id": "uuid", "usuarioId": "uuid", "origen": "MANUAL", "motivo": "...", "horas": 6,
  "restringidaPor": "uuid", "restringidaEn": "2026-11-12T15:00:00.000000Z",
  "venceEn": "2026-11-12T21:00:00.000000Z", "vencida": false, "vigente": true,
  "eventoRestriccion": "uuid", "levantadaEn": null, "levantadaPor": null,
  "motivoLevantamiento": null, "eventoLevantamiento": null }
```

Al vencer, la restricción **no se levanta sola** (acta de la reunión 3: la levanta el administrador): `vencida` pasa a `true` y sigue `vigente`.

### Sobre de los eventos publicados

Es el sobre plano que consume ms01 (`EventoRecibido`, `ConsumidorEventosTest`). Clave de enrutamiento = `tipo`, `message_id` = `eventId`, entrega persistente.

```json
{ "eventId": "uuid", "tipo": "UsuarioRestringido", "version": 1, "productor": "ms09",
  "ocurridoEn": "2026-11-12T15:00:00.000000Z", "usuarioId": "uuid", "motivo": "...",
  "origen": "MANUAL", "horas": 6, "venceEn": "2026-11-12T21:00:00.000000Z", "actorId": "uuid" }

{ "eventId": "uuid", "tipo": "RestriccionLevantada", "version": 1, "productor": "ms09",
  "ocurridoEn": "2026-11-12T18:00:00.000000Z", "usuarioId": "uuid", "motivo": "opcional", "actorId": "uuid" }
```

Obligatorios para ms01: `eventId`, `tipo`, `ocurridoEn`, `usuarioId` y, en `UsuarioRestringido`, `motivo`. Los opcionales sin valor (`motivo`, `actorId`) no viajan.

## Eventos consumidos (RabbitMQ, vhost `/soporte`)

Todos los eventos de negocio del catálogo de eventos (sección 9 del catálogo de arquitectura), entre ellos: `UsuarioRegistrado`, `UsuarioEstadoCambiado`, `HorarioMercadoCambiado`, `OrdenCreada`, `OrdenEstadoCambiado`, `OrdenCancelada`, `OrdenEjecutada`, `OrdenEjecucionParcial`, `OrdenRechazada`, `ComisionLiquidada`, `AsociacionCreada`, `PropuestaCreada`, `PropuestaAprobada`, `OrdenFirmada`.

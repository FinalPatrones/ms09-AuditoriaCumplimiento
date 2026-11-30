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
| GET | `/auditoria/usuarios/{id}/actividad?dias=30` | JWT · `OFICIAL_CUMPLIMIENTO` o `ADMINISTRADOR` | **Implementado (27-nov, UI-OFC-03):** métricas del usuario en los últimos `dias` (1–365) desde `actividad_operacion` (órdenes, ejecuciones, montos, cancelaciones, depósitos, retiros, activos distintos, días activos) frente al **promedio por usuario activo** del mismo periodo, con `factores` (veces el promedio), `serie` diaria, `tickers`, `ordenes` con su último estado según la cadena (db06; `null` y `trazaParcial: true` si no responde), `ordenesAbiertas`, `anomalias`, `restriccion` vigente, `casoFraude` y `numeroDocumento`. 400 si `dias` no es válido. |
| GET, POST | `/auditoria/reportes?limite&pagina` | JWT · `OFICIAL_CUMPLIMIENTO` o `ADMINISTRADOR` | **Implementado (27-nov, UI-OFC-05, HU-52, RF-58, CU-35):** `GET` historial (quién lo generó, roles, cuándo, periodo, alcance y cifras principales). `POST {desde?, hasta?, usuarioId?, cedula?}` (fechas `AAAA-MM-DD`, sin fechas los últimos 30 días, hasta 366 días; con `cedula` —4 a 20 letras o números— el reporte es del usuario que la tiene, buscado como en el filtro por cédula de alertas y casos; 400 en `campos.cedula` si no hay ninguno, si no coincide con `usuarioId` o si varios la tienen) genera y **guarda** el reporte (`reporte_auditoria`) → 201 con `contenido` (resumen, comparación con el promedio —con usuario sus factores; sin usuario los 10 de más monto ejecutado—, anomalías por estado y regla, casos de fraude y restricciones del periodo) y `huella` SHA-256. 400 `DATOS_INVALIDOS` con `campos`. |
| GET | `/auditoria/reportes/{id}?formato=json\|csv\|pdf` | JWT · `OFICIAL_CUMPLIMIENTO` o `ADMINISTRADOR` | **Implementado (27-nov):** el reporte guardado; `csv` (UTF-8 con BOM y `;`, para Excel) o `pdf` como adjunto, con la cabecera `X-Huella-Reporte`. Desde el 30-nov el frontend arma el PDF en el navegador (formato de los informes del inversionista) a partir del `contenido` guardado; este `pdf` se conserva por compatibilidad. 404 si no existe. |
| GET | `/cumplimiento/alertas?estado&usuario&regla&limite&pagina` | JWT · `OFICIAL_CUMPLIMIENTO` o `ADMINISTRADOR` | **Implementado (S6-07):** anomalías detectadas, la más reciente primero. |
| GET, PATCH | `/cumplimiento/alertas/{id}` | JWT · consulta: oficial o administrador · `PATCH`: solo `OFICIAL_CUMPLIMIENTO` | **Implementado (S6-07):** detalle y su investigación (`estado`, `notas`). Reemplaza a `/cumplimiento/investigaciones`. |
| GET | `/cumplimiento/usuarios/{id}/restriccion` | JWT · `ADMINISTRADOR` u `OFICIAL_CUMPLIMIENTO` | **Implementado (S5-16):** restricción vigente; 404 `SIN_RESTRICCION`. |
| POST | `/cumplimiento/usuarios/{id}/restringir` | JWT · `ADMINISTRADOR` u `OFICIAL_CUMPLIMIENTO` | **Implementado (S5-16):** restricción manual de 2 a 24 h; publica `UsuarioRestringido`. |
| POST | `/cumplimiento/usuarios/{id}/levantar-restriccion` | JWT · `ADMINISTRADOR` u `OFICIAL_CUMPLIMIENTO` | **Implementado (S5-16):** levanta la restricción; publica `RestriccionLevantada`. |
| GET | `/admin/reglas-anomalia` | JWT · `ADMINISTRADOR` u `OFICIAL_CUMPLIMIENTO` | **Implementado (S6-07):** reglas con su configuración, parámetros y límites. |
| GET, PUT | `/admin/reglas-anomalia/{codigo}` | JWT · `PUT`: solo `ADMINISTRADOR` | **Implementado (S6-07):** activa, desactiva y parametriza una regla. |
| GET, POST | `/cumplimiento/casos-fraude?estado&usuario&fraudulentos&limite&pagina` | JWT · consulta: oficial, administrador o `JUNTA_DIRECTIVA` · `POST`: oficial o administrador | **Implementado (S7-08, AUD-312):** casos de fraude con el resumen por estado; `POST` abre uno (201, 409 `CASO_ACTIVO_EXISTE`). |
| GET | `/cumplimiento/casos-fraude/{id}` | JWT · oficial, administrador o junta | **Implementado (S7-08):** el caso con sus anomalías y su historial. |
| POST | `/cumplimiento/casos-fraude/{id}/acciones` | JWT · oficial o administrador (la junta: 403) | **Implementado (S7-08):** `NOTA`, `CAMBIO_ESTADO` o `VINCULAR_ANOMALIA`. |
| GET | `/cumplimiento/usuarios/{id}/fraude` | JWT · oficial, administrador o junta | **Implementado (S7-08):** si el usuario está marcado como fraudulento y su caso activo. |

## Eventos publicados (RabbitMQ, con outbox)

| Evento | Canal | Consumidores |
|---|---|---|
| `AnomaliaDetectada` | `/critico` → `/soporte` | ms08 (al usuario, al oficial y al administrador, S7-08), registro de auditoría de ms09 |
| `CasoFraudeActualizado` | `/critico` → `/soporte` | ms08 (al personal interno, S7-08), registro de auditoría de ms09 |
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

### Anomalías (S6-07, AUD-173)

El consumidor de `/soporte` (`consumir_eventos`) pasa cada evento por el detector (`cumplimiento/deteccion.py`) después de registrarlo en la cadena. Solo miran las reglas los eventos de operación (`OrdenCreada`, `OrdenEjecutada`, `OrdenEjecucionParcial`); cada uno se guarda en `actividad_operacion`, que es también el inbox por `eventId`. Las ventanas se miden contra el `ocurridoEn` del evento.

| Regla | Dispara con | Parámetros (defecto) | Restringe por defecto |
|---|---|---|---|
| `RAFAGA_ORDENES` · Ráfaga de órdenes | `OrdenCreada` | `ventana_minutos` (10), `max_ordenes` (10) | sí |
| `VOLUMEN_ATIPICO` · Volumen atípico | `OrdenEjecutada`, `OrdenEjecucionParcial` | `ventana_minutos` (60), `factor` (5), `dias_historia` (30), `monto_minimo` USD (10 000) | no |
| `ORDEN_MONTO_ELEVADO` · Orden de monto elevado (S7-08) | `OrdenCreada` | `monto_maximo` USD (25 000) sobre `montoEstimado` | no |
| `CANCELACIONES_MASIVAS` · Cancelaciones masivas (S7-08) | `OrdenCancelada` con `motivo: USUARIO` | `ventana_minutos` (30), `max_cancelaciones` (5) | no |
| `RETIRO_TRAS_DEPOSITO` · Retiro tras depósito sin operar (S7-08) | `SaldoActualizado` con `tipoMovimiento: RETIRO` | `ventana_minutos` (1440), `porcentaje_retirado` (80), `porcentaje_operado` (20), `monto_minimo` USD (1 000) | no |

Desde S7-08 `actividad_operacion` también guarda `OrdenCancelada` (solo las del usuario: las vencidas o del bróker no cuentan) y `SaldoActualizado` (solo `DEPOSITO` y `RETIRO`, con el monto en valor absoluto, como tipos `DEPOSITO`/`RETIRO`).

Comunes: `restringir` y `horas_restriccion` (2 a 24, defecto 4). Una regla no se vuelve a disparar para el mismo usuario mientras la anomalía anterior esté dentro de la ventana. Si restringe, llama a la misma `restringir` de S5-16 con `origen: AUTOMATICA` y sin actor: publica `UsuarioRestringido` y ms01 pasa al usuario a Operaciones Restringidas. Si el usuario ya estaba restringido, la anomalía se enlaza a la restricción vigente.

**`GET /cumplimiento/alertas`** → `{ alertas: [anomalía], total, pagina, paginas, nuevas }`

```json
{ "id": "uuid", "usuarioId": "uuid", "regla": "RAFAGA_ORDENES", "nombreRegla": "Ráfaga de órdenes",
  "detectadaEn": "…", "ventanaDesde": "…", "ventanaHasta": "…",
  "explicacion": "Creó 12 órdenes en 10 minutos; el umbral es 10.",
  "metricas": { "ordenes": 12, "umbral": 10 }, "parametros": { "ventana_minutos": 10, "max_ordenes": 10,
  "restringir": true, "horas_restriccion": 4 }, "eventoOrigen": "uuid", "eventoAnomalia": "uuid",
  "estado": "NUEVA", "notas": null, "revisadaPor": null, "revisadaEn": null,
  "restriccion": { "…": "como en /cumplimiento/usuarios/{id}/restriccion, con origen AUTOMATICA" } }
```

**`PATCH /cumplimiento/alertas/{id}`** `{ "estado": "EN_INVESTIGACION" | "DESCARTADA" | "CONFIRMADA", "notas": "hasta 2000" }` (uno o ambos). 400 `DATOS_INVALIDOS` con `campos` · 403 si no es el oficial · 404 `ANOMALIA_NO_EXISTE`.

**`PUT /admin/reglas-anomalia/{codigo}`** `{ "activa": bool, "parametros": { … } }` (parcial: lo que no viene se conserva). 400 `DATOS_INVALIDOS` con `campos` (parámetro desconocido, fuera de límites o de otro tipo) · 404 `REGLA_NO_EXISTE`.

**`AnomaliaDetectada`** (sobre plano, `eventId` = `eventoAnomalia`):

```json
{ "eventId": "uuid", "tipo": "AnomaliaDetectada", "version": 1, "productor": "ms09", "ocurridoEn": "…",
  "usuarioId": "uuid", "anomaliaId": "uuid", "regla": "RAFAGA_ORDENES", "nombreRegla": "Ráfaga de órdenes",
  "explicacion": "…", "metricas": { }, "ventanaDesde": "…", "ventanaHasta": "…",
  "restringido": true, "restriccionId": "uuid" }
```

Se publica en `/critico`, como los demás eventos de ms09. Allí la cola `shovel.soporte` escucha `#`, así que se puede enrutar aunque nadie la consuma en `/critico` (el publicador usa `mandatory`).

### Casos de fraude (S7-08, AUD-312)

Un caso agrupa las anomalías de un usuario y lleva su investigación. Tablas `caso_fraude` (un caso activo por usuario), `caso_fraude_anomalia` y `accion_caso` (historial append-only, una fila por paso con actor, roles, estados y nota).

- **Apertura automática:** cada anomalía nueva se vincula al caso activo del usuario; si no hay, se abre uno cuando la anomalía restringió al usuario o cuando es su segunda anomalía en `FRAUDE_DIAS_REINCIDENCIA` días (7). También lo abren a mano el oficial o el administrador.
- **Estados:** `ABIERTO` → `EN_INVESTIGACION` | `CONFIRMADO` | `DESCARTADO`; `EN_INVESTIGACION` → `CONFIRMADO` | `DESCARTADO`; `CONFIRMADO` → `DESCARTADO` (error); `DESCARTADO` → `EN_INVESTIGACION` (reabrir, si no hay otro activo). Confirmar o descartar pide `nota` (5–2000).
- **Confirmar = usuario fraudulento:** restricción `origen: FRAUDE` **sin vencimiento** (`horas` y `venceEn` en `null`; si ya tenía una vigente se convierte) y `UsuarioRestringido` sin `venceEn` con `origen: FRAUDE`. Las anomalías del caso pasan a `CONFIRMADA`. Descartar un caso confirmado levanta esa restricción (`RestriccionLevantada`); las anomalías sin revisar pasan a `DESCARTADA`.
- **Datos personales:** solo la cédula (`numeroDocumento`), tomada de `UsuarioRegistrado`/`DatosIdentificacionActualizados` en db06 (S7-06).

**`GET /cumplimiento/casos-fraude`** → `{ casos: [caso], total, pagina, paginas, porEstado: { ABIERTO: n, … }, puedeGestionar }`

```json
{ "id": "uuid", "numero": 7, "usuarioId": "uuid", "numeroDocumento": "1012345678", "origen": "AUTOMATICO",
  "resumen": "Apertura automática (la regla restringió al usuario). Última: Creó 10 órdenes en 10 minutos…",
  "estado": "CONFIRMADO", "fraudulento": true, "abiertoPor": null, "abiertoEn": "…", "actualizadoEn": "…",
  "cerradoEn": "…", "totalAnomalias": 2, "transiciones": ["DESCARTADO"],
  "restriccion": { "origen": "FRAUDE", "horas": null, "venceEn": null, "vigente": true, "…": "…" } }
```

El detalle agrega `nombre` (nombre y apellido del usuario, resueltos en ms01 con `GET /interno/usuarios/{id}/datos-broker` como la cédula; `null` si ms01 no responde o no lo tiene; no va en la lista ni se guarda), `anomalias` (como en `/cumplimiento/alertas`), `historial` (`{ id, tipo, actorId, actorRoles, sistema, estadoAnterior, estadoNuevo, detalle, anomaliaId, eventoId, creadaEn }`) y `puedeGestionar`.

**`POST /cumplimiento/casos-fraude`** `{ "usuarioId": "uuid", "resumen": "5–500", "anomalias": ["uuid"]? }` → 201 con el detalle · 400 `DATOS_INVALIDOS` · 409 `CASO_ACTIVO_EXISTE` con `casoId`.

**`POST /cumplimiento/casos-fraude/{id}/acciones`** `{ "tipo": "NOTA", "nota" }` · `{ "tipo": "CAMBIO_ESTADO", "estado", "nota"? }` · `{ "tipo": "VINCULAR_ANOMALIA", "anomaliaId" }` → 201 con el detalle · 400 · 403 (junta) · 404 `CASO_NO_EXISTE` · 409 `TRANSICION_INVALIDA`, `CASO_ACTIVO_EXISTE` o `YA_VINCULADA`.

**`CasoFraudeActualizado`** (sobre plano, `eventId` = `accion_caso.evento`): uno por acción.

```json
{ "eventId": "uuid", "tipo": "CasoFraudeActualizado", "version": 1, "productor": "ms09", "ocurridoEn": "…",
  "casoId": "uuid", "numero": 7, "usuarioId": "uuid", "numeroDocumento": "1012345678", "origen": "AUTOMATICO",
  "resumen": "…", "accion": "APERTURA | NOTA | CAMBIO_ESTADO | ANOMALIA_VINCULADA", "estado": "ABIERTO",
  "estadoAnterior": null, "fraudulento": false, "anomalias": 2, "anomaliaId": null, "actorId": null,
  "restringido": true }
```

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

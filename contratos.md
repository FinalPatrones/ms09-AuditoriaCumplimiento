# Contratos — ms09 Auditoría y Cumplimiento

> **Estado: borrador.** Solo se enuncian los endpoints y eventos que debe tener el servicio. Los esquemas de petición y respuesta, los códigos de error y el versionado se definirán durante el desarrollo.

**Convenciones de rutas**

- Las rutas públicas se exponen como `/api/<ruta>` a través de inf01 (Nginx) y requieren el JWT emitido por ms01.

## Endpoints REST

| Método | Ruta | Acceso | Descripción |
|---|---|---|---|
| GET | `/auditoria/eventos?limite&antes` | JWT · `OFICIAL_CUMPLIMIENTO` | **Implementado (S5-03):** registros del más reciente al más antiguo, paginados por secuencia. Los filtros (usuario, fechas, tipo, activo) llegan en S6-06. |
| GET | `/auditoria/cadena/verificacion` | JWT · `OFICIAL_CUMPLIMIENTO` | **Implementado (S5-03):** verifica el encadenamiento por hash de todo el registro. |
| GET | `/auditoria/ordenes/{id}/traza` | JWT · legal/cumplimiento | Trazabilidad completa de una orden. |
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

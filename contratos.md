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
| POST | `/cumplimiento/usuarios/{id}/restringir` | JWT · legal/cumplimiento | Restricción manual. |
| POST | `/cumplimiento/usuarios/{id}/levantar-restriccion` | JWT · legal/cumplimiento | Levanta la restricción al cerrar la investigación. |
| GET, PUT | `/admin/reglas-anomalia` | JWT · administrador | Activa y parametriza las reglas. |

## Eventos publicados (RabbitMQ, con outbox)

| Evento | Canal | Consumidores |
|---|---|---|
| `AnomaliaDetectada` | `/soporte` | ms08 |
| `UsuarioRestringido` | `/critico` → `/soporte` | ms01, ms04, ms08 |
| `RestriccionLevantada` | `/critico` → `/soporte` | ms01, ms04, ms08 |

> ms09 consume en `/soporte` pero publica `UsuarioRestringido` y `RestriccionLevantada`, que deben llegar a ms01 y ms04 en `/critico`. Hay que definir si ms09 publica directamente en `/critico` o si se configura un Shovel en sentido inverso.

## Eventos consumidos (RabbitMQ, vhost `/soporte`)

Todos los eventos de negocio del catálogo de eventos (sección 9 del catálogo de arquitectura), entre ellos: `UsuarioRegistrado`, `UsuarioEstadoCambiado`, `HorarioMercadoCambiado`, `OrdenCreada`, `OrdenEstadoCambiado`, `OrdenCancelada`, `OrdenEjecutada`, `OrdenEjecucionParcial`, `OrdenRechazada`, `ComisionLiquidada`, `AsociacionCreada`, `PropuestaCreada`, `PropuestaAprobada`, `OrdenFirmada`.

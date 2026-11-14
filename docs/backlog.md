# Backlog de ms09 · Auditoría y Cumplimiento

## Hecho

- [x] 10-nov · Registro inmutable de eventos en db06 encadenado por hash (S5-03, AUD-158).
- [x] 12-nov · Restricción manual y publicación de `UsuarioRestringido` / `RestriccionLevantada` por outbox (S5-16).
- [x] 14-nov · Filtros de `/auditoria/eventos` (usuario, orden, activo, tipo, estado, periodo) y `GET /auditoria/ordenes/{id}/traza`; el administrador consulta con datos personales enmascarados (S6-06, AUD-172).

- [x] 14-nov · Reglas de anomalía como plugins (`RAFAGA_ORDENES`, `VOLUMEN_ATIPICO`), detector en el consumidor, restricción automática, `AnomaliaDetectada`, `/cumplimiento/alertas` con investigación y `/admin/reglas-anomalia` (S6-07, AUD-173).

## Pendiente

- [ ] ms08: avisar a los oficiales de cumplimiento con `AnomaliaDetectada` (hoy solo la ven en la pantalla de alertas).
- [ ] `GET /auditoria/usuarios/{id}/actividad` y reportes de auditoría (`/auditoria/reportes`).
- [ ] Documentación OpenAPI generada desde el código en `/docs/` (regla §10): ms09 aún no la publica.
- [ ] `estado` como campo indexado cuando empiece un índice mensual nuevo, si el volumen hace lentos los *runtime fields*.

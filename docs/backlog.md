# Backlog de ms09 · Auditoría y Cumplimiento

## Hecho

- [x] 10-nov · Registro inmutable de eventos en db06 encadenado por hash (S5-03, AUD-158).
- [x] 12-nov · Restricción manual y publicación de `UsuarioRestringido` / `RestriccionLevantada` por outbox (S5-16).
- [x] 14-nov · Filtros de `/auditoria/eventos` (usuario, orden, activo, tipo, estado, periodo) y `GET /auditoria/ordenes/{id}/traza`; el administrador consulta con datos personales enmascarados (S6-06, AUD-172).

## Pendiente

- [ ] Detección de volumen anómalo con reglas parametrizables y restricción automática (S6-07, AUD-173).
- [ ] `GET /auditoria/usuarios/{id}/actividad` y reportes de auditoría (`/auditoria/reportes`).
- [ ] Documentación OpenAPI generada desde el código en `/docs/` (regla §10): ms09 aún no la publica.
- [ ] `estado` como campo indexado cuando empiece un índice mensual nuevo, si el volumen hace lentos los *runtime fields*.

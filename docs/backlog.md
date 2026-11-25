# Backlog de ms09 · Auditoría y Cumplimiento

## Hecho

- [x] 10-nov · Registro inmutable de eventos en db06 encadenado por hash (S5-03, AUD-158).
- [x] 12-nov · Restricción manual y publicación de `UsuarioRestringido` / `RestriccionLevantada` por outbox (S5-16).
- [x] 14-nov · Filtros de `/auditoria/eventos` (usuario, orden, activo, tipo, estado, periodo) y `GET /auditoria/ordenes/{id}/traza`; el administrador consulta con datos personales enmascarados (S6-06, AUD-172).
- [x] 25-nov · **Restricción de datos sensibles en auditoría (S7-06).** Los endpoints de consulta (`/auditoria/eventos`, `/auditoria/ordenes/{id}/traza`) exponen de cada usuario **solo la cédula** (`numeroDocumento`); el resto de PII (nombres, correo, teléfono, tipo de documento, dirección, fecha de nacimiento, países, IP…) y los secretos (contraseñas, tokens, claves, apiKey, OTP…) salen como `"***"`, también dentro de `evento` y a cualquier profundidad.
  - **Criterio de terminado:** ✅ solo se expone la cédula; ✅ no se filtran contraseñas/tokens/direcciones/correos/teléfonos ni en campos estructurados ni en payloads serializados; ✅ RBAC conservado; ✅ el registro histórico de db06 no se altera; ✅ frontend restringido desde el contrato; ✅ trazabilidad intacta.
  - **Notas técnicas:**
    - `auditoria/privacidad.py` reescrito: `sanitizar` (alias de compatibilidad `enmascarar`) con lista blanca de identidad (`CAMPOS_CEDULA`) + lista negra de PII (`CAMPOS_PERSONALES`) + detección de secretos por subcadena (`SUBCADENAS_SECRETAS`). `identificacion` es contenedor: se desciende para dejar solo la cédula.
    - `auditoria/views.py`: la sanitización se aplica **siempre** (se quitó la exención del oficial de cumplimiento, `request.datos_completos`). El contrato devuelve `datosCompletos: false` (compatibilidad) y `datoPersonalVisible: "cedula"`. RBAC intacto en `solo_cumplimiento` (OFICIAL_CUMPLIMIENTO o ADMINISTRADOR; otro rol 403).
    - Frontend (`core/auditoria.ts`, `paginas/cumplimiento/busqueda.ts` y `traza-orden.ts`, i18n `es/en`): el aviso explica que solo se muestra la cédula y se muestra para todos los roles; tipos con `datoPersonalVisible`.
    - Pruebas: unitarias de `sanitizar`/`es_cedula`/`es_secreto`, de las vistas (oficial y admin reciben solo la cédula) y de la traza; colección Postman y sembrador actualizados; `make calidad` verde (Ruff + Pylint 10/10, 127 pruebas). Pruebas de lectura ejecutadas contra el servidor `ubuntu@172.195.105.49` por SSH **sin modificar nada en el servidor**.

## Pendiente

- [ ] Detección de volumen anómalo con reglas parametrizables y restricción automática (S6-07, AUD-173).
- [ ] `GET /auditoria/usuarios/{id}/actividad` y reportes de auditoría (`/auditoria/reportes`).
- [ ] Documentación OpenAPI generada desde el código en `/docs/` (regla §10): ms09 aún no la publica.
- [ ] `estado` como campo indexado cuando empiece un índice mensual nuevo, si el volumen hace lentos los *runtime fields*.

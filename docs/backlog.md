# Backlog de ms09 · Auditoría y Cumplimiento

## Hecho

- [x] 30-nov · **Reportes de auditoría (UI-OFC-05): filtro por cédula y PDF con el formato de los informes.** `POST /auditoria/reportes` acepta `cedula` (4 a 20 letras o números): el reporte es del usuario que la tiene. Se busca como en el filtro por cédula de alertas y casos (`casos.usuarios_con_cedula`: usuarios recientes de db06 resueltos en ms01), más los casos de fraude con esa cédula guardada. 400 `DATOS_INVALIDOS` en `campos.cedula` si no hay usuario, si no coincide con `usuarioId` o si varios la tienen. Con la cédula ya conocida no se vuelve a pedir a ms01.
  - **PDF:** el frontend lo arma en el navegador con jsPDF y el andamiaje de los informes del inversionista (`compartido/informe-pdf.ts`: portada, indicadores, tablas y pie numerado) a partir del `contenido` guardado, así que las cifras son las mismas que respalda la huella. `GET /auditoria/reportes/{id}?formato=pdf` se conserva por compatibilidad, pero la pantalla ya no lo usa.
  - Frontend: campo "Cédula", sin el texto de ayuda del UUID, errores de cédula junto al campo; `paginas/cumplimiento/reporte-auditoria-pdf.ts` y `numerarInformePdf` con encabezado configurable.
  - Limitación: la cédula solo encuentra usuarios que aparecen en la cadena de auditoría reciente (`MS09_CEDULA_BUSQUEDA_MAXIMA`) o en un caso de fraude, porque ms01 no ofrece búsqueda por documento.
  - Pruebas: `test_reportes.py` (por cédula, cédula + usuario, formato, sin usuario, no coincide, varios, cédula guardada en un caso). Ruff + Pylint 10/10, 226 pruebas.

- [x] 30-nov · **Nombre del usuario en el detalle del caso de fraude (UI-OFC-08).** `GET /cumplimiento/casos-fraude/{id}` (y las respuestas con el detalle de `POST /casos-fraude` y `POST /casos-fraude/{id}/acciones`) agrega `nombre` (nombre + apellido) para que el oficial, el administrador y la junta identifiquen a la persona investigada. El frontend lo muestra debajo de la cédula ("No registrado" si falta).
  - **Excepción acotada a S7-06:** el nombre sale **solo en el detalle del caso**; no va en la lista de casos, ni en alertas, ni en la búsqueda o traza de auditoría (siguen mostrando solo la cédula). No se guarda en db06 ni viaja por eventos.
  - `auditoria/identidad_ms01.py`: nueva `obtener_identidad` (cédula + nombre desde `identidad.nombre`/`identidad.apellido` de `GET /interno/usuarios/{id}/datos-broker`); `obtener_cedula` se apoya en ella y **nunca** devuelve el nombre. `cumplimiento/casos.nombre_de()` y `vistas_casos.caso_json(detalle=True)`. Tolerante a fallos: si ms01 no responde, `nombre: null`.
  - **No se modificó ms01:** el endpoint interno ya devolvía nombre y apellido. Frontend: `CasoFraude.nombre`, `caso-fraude.ts`, i18n `casosFraude.nombre`/`sinNombre`.
  - Pruebas: `test_identidad_ms01.py` (identidad completa, la cédula no trae el nombre, solo nombre, sin datos, ms01 caído), `test_casos.py` (`nombre_de`) y `test_vistas_casos.py` (nombre en el detalle para los tres roles, no en la lista, `null` sin datos). Ruff + Pylint 10/10, 223 pruebas.

- [x] 27-nov · **Actividad del usuario investigado y reportes de auditoría (UI-OFC-03, UI-OFC-05, HU-51/52/53, RF-58, CU-35):** `GET /auditoria/usuarios/{id}/actividad?dias=` (métricas frente al promedio por usuario activo, serie diaria, órdenes con su último estado, anomalías, restricción y caso), `GET·POST /auditoria/reportes` y `GET /auditoria/reportes/{id}?formato=json|csv|pdf` (reporte guardado con huella SHA-256 e historial). Migración `0004_reportes_auditoria`. Rama `feat/ms09/auditoria/actividad-usuario-y-reportes`. Apunte `2026-11-27-actividad-y-reportes.md`.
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
- [x] 26-nov · **Mostrar la cédula en la auditoría resolviéndola contra ms01 (S7-06, opción B).** El evento `UsuarioRegistrado` no trae el documento (ms01 lo guarda cifrado y no lo publica, por minimización de datos). ms09 lo pide bajo demanda a `GET http://ms01:8080/interno/usuarios/{id}/datos-broker` (red backend, sin JWT) y añade la cédula en el campo `cedula` de cada evento y en `orden.cedula` de la traza.
  - `auditoria/identidad_ms01.py` (nuevo): `obtener_cedula` + `ResolutorCedulas` (caché por `usuarioId` durante la petición, una sola conexión httpx). Tolerante a fallos: si ms01 no responde/da 404/timeout, devuelve `None` y la auditoría se muestra sin la cédula (nunca 5xx).
  - `auditoria/views.py`: enriquece `/auditoria/eventos` y `/auditoria/ordenes/{id}/traza` con la cédula tras sanitizar.
  - `config/settings.py`: `MS01_URL` (`http://ms01:8080`) y `MS01_TIMEOUT_SEGUNDOS` (`3`). Dependencias: `httpx` (prod), `respx` (dev).
  - **No se modificó ms01** ni el contrato de sus eventos: la cédula no viaja por el bus (minimización intacta); solo ms09, con el rol legal, la consulta.
  - Pruebas: `test_identidad_ms01.py` (respx: 200/404/5xx/timeout/sin documento/caché) y `test_cedula_vistas.py` (la cédula aparece en eventos y traza; ms01 caído no rompe la auditoría). `make calidad` verde (Ruff + Pylint 10/10, 143 pruebas, cobertura 99 %).
- [x] 26-nov · **Cédula en alertas y casos de fraude, y filtro por cédula (S7-06).** `/cumplimiento/alertas` devuelve la cédula de cada anomalía y acepta `?cedula`; `/cumplimiento/casos-fraude` acepta `?cedula` (la cédula ya se mostraba en lista y detalle).
  - **Una sola fuente de la cédula (unificada con el registro de auditoría):** `cumplimiento/casos.cedula_de()` resuelve contra **ms01** (`auditoria.identidad_ms01.obtener_cedula`, `GET /interno/usuarios/{id}/datos-broker`), no desde db06. Antes usaba la cadena de auditoría, pero los eventos reales no traen `numeroDocumento` (ms01 no lo publica), así que casi nunca aparecía; con ms01 la cédula sale igual en búsqueda, alertas y casos.
  - `ResolutorCedulas` cachea por `usuarioId` en la petición (delega en `cedula_de`). `usuarios_con_cedula(cedula)` filtra alertas: ms01 no tiene búsqueda inversa, así que lista los usuarios recientes de db06 y resuelve su cédula en ms01 (tope `MS09_CEDULA_BUSQUEDA_MAXIMA`). Casos filtra por la columna `numero_documento` (SQL directo).
  - Tolerante a fallos: si ms01/db06 no responden, la cédula no aparece y las vistas no fallan. `make calidad` verde (Ruff + Pylint 10/10, 203 pruebas).

- [x] 14-nov · Reglas de anomalía como plugins (`RAFAGA_ORDENES`, `VOLUMEN_ATIPICO`), detector en el consumidor, restricción automática, `AnomaliaDetectada`, `/cumplimiento/alertas` con investigación y `/admin/reglas-anomalia` (S6-07, AUD-173).

- [x] 25-nov · **Rescate de AUD-173.** El PR #5 (volumen anómalo) se fusionó en la rama de AUD-172 *después* de que esta llegara a `main`, así que nunca llegó a `main` ni a producción (la VPS solo tenía la migración 0001). Se trajo con `cherry-pick` a `feat/ms09/cumplimiento/fraude-y-alertas` y se reconcilió con S7-06.
- [x] 25-nov · **Transacciones raras y usuarios fraudulentos (S7-08, AUD-312):** reglas `ORDEN_MONTO_ELEVADO`, `CANCELACIONES_MASIVAS` y `RETIRO_TRAS_DEPOSITO`; casos de fraude con apertura automática, historial append-only, `CasoFraudeActualizado`, confirmación = restricción `FRAUDE` sin vencimiento; API `/cumplimiento/casos-fraude` (la junta solo consulta). Migración 0003.

## Pendiente

- [ ] Si ms04 llega a retener órdenes durante una restricción, mostrarlas en la ficha y elegir al levantar si se reanudan o se cancelan.
- [ ] ms08: avisar a los oficiales de cumplimiento con `AnomaliaDetectada` (hoy solo la ven en la pantalla de alertas).
- [ ] `GET /auditoria/usuarios/{id}/actividad` y reportes de auditoría (`/auditoria/reportes`).
- [ ] Documentación OpenAPI generada desde el código en `/docs/` (regla §10): ms09 aún no la publica.
- [ ] `estado` como campo indexado cuando empiece un índice mensual nuevo, si el volumen hace lentos los *runtime fields*.
- [ ] Pantalla UI-OFC-03 (ficha del investigado) con `GET /cumplimiento/usuarios/{id}/fraude`.
- [ ] Si `CasoFraude.numero` se vuelve concurrido, reemplazar `Max+1` por una secuencia.

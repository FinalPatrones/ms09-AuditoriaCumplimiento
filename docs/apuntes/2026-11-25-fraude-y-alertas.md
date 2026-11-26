# 2026-11-25 · Transacciones raras y usuarios fraudulentos (S7-08, AUD-312)

## Hallazgo: AUD-173 no estaba en `main`

El PR #5 (`feat/ms09/cumplimiento/volumen-anomalo`) tenía como base `feat/ms09/auditoria/traza-orden-y-filtros` y se fusionó ahí el 14-nov, **después** de que esa rama ya hubiera llegado a `main` (PR #4). Resultado: la detección de anomalías, `/cumplimiento/alertas` y `/admin/reglas-anomalia` nunca llegaron a `main` ni a la VPS (`showmigrations` en producción: solo `0001_inicial`), aunque AUD-173 figura como VERIFICADO y el frontend ya llama a esos endpoints. Se trajo el commit `85994b9` con `cherry-pick` a esta rama; el único conflicto (colección Postman) se resolvió conservando las pruebas de S7-06.

## Qué se hizo

- **Reglas nuevas** (`cumplimiento/reglas.py`), solo marcan por defecto:
  - `ORDEN_MONTO_ELEVADO`: una orden con `montoEstimado` ≥ 25 000 USD.
  - `CANCELACIONES_MASIVAS`: ≥ 5 órdenes canceladas **por el usuario** en 30 min (*spoofing*/*layering*). Las vencidas y las del bróker no cuentan.
  - `RETIRO_TRAS_DEPOSITO`: retira ≥ 80 % de lo depositado en 24 h habiendo operado ≤ 20 % (lavado: el dinero solo pasa por la cuenta).
- **Detector:** ahora también guarda `OrdenCancelada` del usuario y `SaldoActualizado` (`DEPOSITO`/`RETIRO`, monto absoluto) en `actividad_operacion`; las reglas miran el tipo de actividad, no el del evento.
- **Casos de fraude** (`cumplimiento/casos.py`, `vistas_casos.py`, migración 0003): ver `contratos.md` § Casos de fraude. Apertura automática (anomalía que restringe o reincidencia en 7 días), un caso activo por usuario, historial `accion_caso` append-only, `CasoFraudeActualizado` por cada acción. Confirmar marca al usuario como fraudulento: restricción `origen: FRAUDE` sin vencimiento (`horas` y `vence_en` pasan a admitir `NULL`). Descartar un confirmado la levanta.
- **Permisos:** oficial de cumplimiento y administrador gestionan; la junta directiva solo consulta (AUD-312 pide administrador, junta y auditoría).

## Decisiones

- **Confirmar convierte la restricción vigente** en la de fraude en lugar de levantarla y abrir otra: así ms01 nunca ve al usuario activo entre los dos eventos. Se publica igual un `UsuarioRestringido` (ms01 ignora el repetido; ms08 avisa con el motivo de fraude).
- **Sin cambio en ms01 para "fraudulento"**: se reutiliza `UsuarioRestringido` (ya enlazado en inf05). El estado "fraudulento" vive en ms09 (`/cumplimiento/usuarios/{id}/fraude`).
- **Cédula** del caso: se busca en db06 (`UsuarioRegistrado`/`DatosIdentificacionActualizados`); si db06 no responde, queda vacía y no se bloquea la apertura.
- `CasoFraudeActualizado` va por el mismo outbox → `/critico` → Shovel → `/soporte`: el consumidor de ms09 lo encadena en db06 (trazabilidad) y ms08 lo avisa. Sin cambios en inf05.

## Verificación

- `make calidad`: compileall, Ruff, Pylint 10/10, pruebas con cobertura **99 %** (nuevas: `test_reglas_s708`, `test_casos`, `test_vistas_casos`).
- Postman (`make integracion`) contra ms09 local (SQLite) con Elasticsearch 9.5.5 temporal, sembrado con `sembrar_auditoria.py` y `sembrar_anomalias.py`: **25 peticiones, 38 aserciones, 0 fallas**. La ráfaga sembrada abre sola el caso; el oficial lo confirma y queda la restricción `FRAUDE` sin vencimiento.

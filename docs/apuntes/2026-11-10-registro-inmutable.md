# Registro inmutable de eventos de negocio (S5-03)

10-nov-2026 · HU-48 · RF-19 · depende de AUD-199 (cola `ms09.eventos` en `/soporte`)

## Qué se hizo

- Consumidor de `ms09.eventos` (`consumir_eventos`) que guarda cada evento en db06 (`auditoria-AAAA.MM`) encadenado por hash.
- API para el frontend: `GET /auditoria/eventos` y `GET /auditoria/cadena/verificacion` (solo `OFICIAL_CUMPLIMIENTO`).
- Comando `verificar_cadena` para la prueba de integridad desde consola.
- Calidad como en ms05: Ruff, Pylint, cobertura ≥ 80 % y workflow `calidad.yml`.

## Decisiones

- **Una sola cadena global y un solo escritor.** La secuencia es global (no por usuario ni por orden) para que borrar cualquier registro deje un hueco detectable. Por eso hay un único consumidor, con prefetch 1.
- **`_id` = `eventId` y `create`.** Es el identificador determinista que pide la tarea: un reintento choca con su propio documento (409) y no se duplica.
- **Índice mensual por `ocurridoEn`, no por la hora de registro.** Un reintento a fin de mes cae en el mismo índice y el 409 lo sigue frenando.
- **Cabeza de la cadena en memoria, releída ante cualquier duda.** Tras un error de escritura (por ejemplo, un timeout con el documento ya guardado) se relee el último registro de db06; así la cadena nunca se bifurca.
- **El evento original se guarda sin indexar** (`enabled: false`): queda idéntico para recalcular el hash, traiga los campos que traiga, y el mapeo `strict` no crece. Lo que se busca (tipo, productor, fechas, usuario, orden, ticker) se copia al nivel superior.
- **NaN e Infinity se rechazan** al leer el sobre: no tienen forma canónica en JSON.

## Pruebas

- Unitarias de la cadena (`test_cadena.py`): fórmula escrita a mano, enlace, edición, edición con hash recalculado, borrado, repetidos e inserción falsa.
- Integración con eventos simulados de un flujo de compra (`test_consumidor.py`): orden, reproceso sin duplicados, alteración y borrado a mano.
- Contra Elasticsearch real (`test_elasticsearch_real.py`; se salta sin `ELASTICSEARCH_URL_PRUEBAS`).
- 67 pruebas, cobertura 99 %.

## Para revisar a mano (uso de IA)

El algoritmo de hash y su verificación están en `auditoria/cadena.py` (unas 70 líneas), y la fórmula está escrita de nuevo a mano en `test_formula_del_hash`.

## Orden de despliegue

1. inf05 (rol `bases_datos`): crea db06 y el usuario `ms09`, y escribe `ms09.datos.env`.
2. inf04: agrega `ms09-consumidor` al compose.
3. ms09: el CD recrea `ms09` y `ms09-consumidor`.
4. FrontEnd: pantalla UI-OFC-02.

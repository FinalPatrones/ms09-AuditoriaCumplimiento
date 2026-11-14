# 2026-11-14 · Traza de una orden y filtros de auditoría (S6-06, AUD-172)

## Qué se hizo

- **`GET /auditoria/eventos`** acepta filtros combinables: `usuario`, `orden`, `ticker`, `tipo` (varios por coma), `estado` (de la orden) y `desde`/`hasta`. Pagina con `search_after` sobre la secuencia en lugar de un `range`, como pide la tarea para volúmenes grandes.
- **`GET /auditoria/ordenes/{id}/traza`**: etapas de la orden (creación, validación, envío, ejecución, revisión, rechazo, cancelación), estado actual, hitos cumplidos, condiciones de mercado de cada paso y los eventos de su mercado (aperturas, cierres, cambios de horario) mientras estuvo viva. La lógica está en `auditoria/traza.py`, una función pura.
- **Acceso por rol:** el oficial de cumplimiento (rol legal) ve todo; el administrador entra con los datos personales enmascarados (`auditoria/privacidad.py`). Antes el administrador recibía 403. Otro rol sigue en 403.

## Decisiones

- **Estado y mercado con *runtime fields*.** `evento` se guarda con `enabled: false` (para conservarlo idéntico) y el mapeo es `dynamic: strict`. Agregar un campo `estado` al mapeo exigía cambiar la plantilla y los índices mensuales ya creados (con un mapeo estricto, un documento con el campo nuevo en el índice viejo iría a la DLQ). Con *runtime fields* en la consulta (`params._source.evento…`) no cambia nada de lo guardado. El costo es leer el `_source` de los candidatos; con los otros filtros indexados por delante y el volumen del proyecto es despreciable. Si crece, se agrega `estado` al mapeo cuando empiece un índice mensual nuevo.
- **El estado que deja cada evento** sale de `estadoNuevo` (`OrdenEstadoCambiado`) o del tipo (`OrdenEjecutada` → `EJECUTADA`, `OrdenCancelada` con `motivo=VENCIMIENTO` → `EXPIRADA`…). La misma regla está en Python (`estado_de`) para el doble en memoria y en Painless.
- **Orden de las etapas:** en producción la confirmación (`null → PENDIENTE`) se encadena antes que `OrdenCreada` (salen de la misma transacción de ms04). La traza ordena por `ocurridoEn` y desempata por etapa.
- **Enmascarar en la respuesta, no en el registro:** db06 no cambia y la verificación de la cadena sigue hecha en ms09 con los datos completos.

## Verificación

- `make calidad`: Ruff sin hallazgos, Pylint 10/10, 124 pruebas (25 nuevas), cobertura 99 %.
- Integración con Elasticsearch 9.5.5 real (la versión de db06), donde de verdad se ejecutan los scripts Painless:
  `ELASTICSEARCH_URL_PRUEBAS=http://localhost:9201 python manage.py test auditoria.tests.test_elasticsearch_real` → 2/2.
  Se corrigió la limpieza de esa prueba: Elasticsearch 9 no borra índices con comodín (`action.destructive_requires_name`).
- Postman (`make integracion`) contra ms09 local sembrado con `postman/sembrar_auditoria.py`: 9 peticiones, 15 aserciones, 0 fallas.

```sh
docker run -d --rm --name es-ms09 -p 127.0.0.1:9201:9200 -e discovery.type=single-node \
  -e xpack.security.enabled=false -e ES_JAVA_OPTS="-Xms256m -Xmx256m" docker.elastic.co/elasticsearch/elasticsearch:9.5.5
export AUDITORIA_PREFIJO_INDICE=postman-ms09 ELASTICSEARCH_URL=http://localhost:9201
python manage.py migrate && python manage.py shell < postman/sembrar_auditoria.py
python manage.py runserver 127.0.0.1:8109 &
make integracion
```

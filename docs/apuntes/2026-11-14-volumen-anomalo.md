# 2026-11-14 · Volumen anómalo y restricción automática (S6-07, AUD-173)

## Qué se hizo

- **Reglas como plugins** (`cumplimiento/reglas.py`): cada regla es una clase registrada con `@registrar`. Declara qué eventos la disparan, sus parámetros (defecto y límites) y `evaluar`, que devuelve un `Hallazgo` con la explicación legible de por qué se marcó al usuario. Hay dos:
  - `RAFAGA_ORDENES`: N órdenes en M minutos. Restringe por defecto (criterio de terminado de la tarea).
  - `VOLUMEN_ATIPICO`: monto ejecutado en la ventana contra el promedio por ventana del propio usuario. Solo marca por defecto: restringir por volumen es una decisión de cumplimiento.
- **Detector** (`cumplimiento/deteccion.py`): lo llama el consumidor de `/soporte` después de registrar el evento en la cadena. Guarda la operación en `actividad_operacion` (que también es el inbox por `eventId`), evalúa las reglas activas y, por cada hallazgo, guarda la `Anomalia`, encola `AnomaliaDetectada` y, si corresponde, restringe con `origen=AUTOMATICA` usando la `restringir` de S5-16. Así se publica `UsuarioRestringido` y ms01 pasa al usuario a Operaciones Restringidas.
- **API:**
  - `GET /cumplimiento/alertas` (lista con filtros);
  - `GET` y `PATCH /cumplimiento/alertas/{id}` (la investigación, solo el oficial);
  - `GET /admin/reglas-anomalia` y `GET` y `PUT /admin/reglas-anomalia/{codigo}` (solo el administrador cambia).
- **Migración** `0002_anomalias`: crea `regla_anomalia`, `actividad_operacion` y `anomalia`.

## Decisiones

- **La investigación vive en la anomalía** (`estado` y `notas`), no en un recurso `/investigaciones` aparte. Para un proyecto de este tamaño, una anomalía es una investigación; separar las dos tablas no aportaba nada. Queda anotado en el contrato.
- **La detección corre en el consumidor de auditoría** y no en un consumidor nuevo. Los eventos ya llegan ahí (binding `#`) y el orden de llegada se respeta (prefetch 1). Se ejecuta también con un evento repetido: si un intento anterior se cayó entre el registro en db06 y la detección, la reentrega la completa. Para eso existe el inbox de `actividad_operacion`. Si la detección falla, el mensaje se reencola, igual que cuando db06 está caída.
- **Ventanas contra `ocurridoEn`, no contra el reloj:** reprocesar eventos viejos da el mismo resultado.
- **Sin repetir:** una regla no se vuelve a disparar para el mismo usuario mientras la anomalía anterior siga dentro de la ventana. Si el usuario ya estaba restringido, la anomalía se enlaza a la restricción vigente.
- **`AnomaliaDetectada` por `/critico`,** como los demás eventos de ms09. Se puede enrutar porque la cola del Shovel escucha `#`; llega a `/soporte` para ms08. **Pendiente en ms08:** avisar a los oficiales de cumplimiento con ese evento. Hoy la alerta a cumplimiento es la pantalla de alertas (UI-OFC-01), con el contador de nuevas.

## Verificación

- `make calidad`: Ruff sin hallazgos, Pylint 10/10, **155 pruebas** (31 nuevas) y cobertura del **99 %**. Se cubren ventanas, umbrales, usuarios independientes, idempotencia, reglas inactivas, restricción enlazada, permisos y validaciones.
- **PostgreSQL 18:** la misma suite contra un PostgreSQL 18 temporal pasa las 155 pruebas (migración, `Sum` de decimales y `JSONField`):
  `DATABASE_URL=postgres://postgres:prueba@127.0.0.1:15499/ms09 python manage.py test`.
- **Postman** (`make integracion`), con `postman/sembrar_auditoria.py` y `postman/sembrar_anomalias.py`: **16 peticiones, 24 aserciones, 0 fallas**. Una ráfaga sembrada de 10 órdenes en un minuto aparece en `/cumplimiento/alertas` con su explicación y una restricción `AUTOMATICA`.

# Publicar UsuarioRestringido y RestriccionLevantada (S5-16)

12-nov-2026 · Sprint 5 · RF-20, RF-33, RF-48 · CU-06, CU-21 · cierra de punta a punta AUD-215 (consumidor de ms01) · adelanta la publicación de AUD-173 (S6-07)

## Qué se hizo

- **db01 `bd_cumplimiento`** (`DATABASE_URL` de `ms09.datos.env`; SQLite en local): tablas `restriccion` y `outbox`. El web aplica las migraciones al arrancar (`MS09_MIGRAR=1`, `docker-entrypoint.sh`, igual que ms05).
- **API** (app `cumplimiento`, rol `ADMINISTRADOR` u `OFICIAL_CUMPLIMIENTO`):
  - `POST /cumplimiento/usuarios/{id}/restringir` `{motivo, horas}` → 201.
  - `POST /cumplimiento/usuarios/{id}/levantar-restriccion` `{motivo?}` → 200.
  - `GET /cumplimiento/usuarios/{id}/restriccion` → la vigente, o 404 `SIN_RESTRICCION`.
- **Outbox**: la restricción y su evento se guardan en la misma transacción. `publicar_outbox` (contenedor `ms09-publicador` de inf04) los publica en `acciones.eventos` de `/critico` con publisher confirms, `mandatory`, entrega persistente y `message_id` = `eventId`.
- **`reenviar_evento <eventId>`**: deja pendiente otra vez un evento ya publicado, con el mismo `eventId`, para probar el inbox de ms01.
- **Frontend**: en Administración → Usuarios, el inversionista activo tiene **Restringir** (horas de 2 a 24 y motivo) y el restringido tiene **Levantar restricción**, que muestra desde cuándo está restringido, el motivo y si ya venció.
- **Prueba de punta a punta**: `pruebas/restriccion_punta_a_punta.sh`.

## Decisiones

### Camino del evento: (a) ms09 publica directo en `/critico`

Se descarta (b), el Shovel inverso `/soporte` → `/critico`:

- **inf05 ya lo permite.** `ms09` está en `inf02_publicadores.critico`, recibe `RABBITMQ_URL_CRITICO` en `ms09.datos.env` y tiene permiso de escribir en `acciones.eventos` de `/critico`. Las colas `ms01.eventos` y `ms04.eventos` ya enlazan `UsuarioRestringido` y `RestriccionLevantada`. No hace falta tocar inf05.
- **Un Shovel inverso hace un bucle.** El Shovel `critico-a-soporte` copia todo `/critico` (`#`) a `/soporte`, así que un evento que pase de `/soporte` a `/critico` volvería a `/soporte`. Habría que filtrarlo por clave en los dos sentidos, y cualquier binding nuevo lo rompería.
- **Son eventos críticos.** Restringir a un usuario cambia lo que puede operar. `/critico` rechaza cuando la cola está llena (`reject-publish`) y el publicador reintenta desde el outbox; `/soporte` descarta lo más viejo (`drop-head`).
- **Auditoría y ms08 los siguen recibiendo**: el Shovel los copia a `/soporte`, donde `ms09.eventos` y `ms08.eventos` enlazan `#`. ms09 registra en la cadena sus propios eventos, como los de cualquier productor.

ms09 queda con dos conexiones: consume en `/soporte` (`RABBITMQ_URL_SOPORTE`) y publica en `/critico` (`RABBITMQ_URL_CRITICO`), con el mismo usuario `ms09`.

### Duración de 2 a 24 horas, y la levanta el administrador

El acta de la reunión 3 (5-nov) dice: *"el intervalo de restricción podrá ser de 2 a 24 horas, y será el administrador quien la levante"*. Se interpretó así:

- La restricción guarda `horas` (de 2 a 24) y `venceEn`.
- **Al vencer no se levanta sola.** Sigue vigente y la API la marca como `vencida: true`, para que el administrador sepa que ya cumplió el plazo y la levante.
- El catálogo le asigna levantar la restricción al oficial de cumplimiento (CU-21, RF-33) y el acta al administrador, así que **los dos roles** pueden restringir y levantar.

Si el cliente quería que la restricción se levantara sola al cumplir el plazo, basta un comando periódico que llame a `levantar()` para las vencidas. **Confirmar con el cliente.**

### Otras

- **Una sola restricción vigente por usuario**: índice único parcial (`levantada_en IS NULL`). Si llega una segunda (también si dos peticiones llegan al mismo tiempo), la respuesta es 409 `YA_RESTRINGIDO`.
- **Levantar sin restricción en ms09 publica igual.** El administrador puede haber restringido directo en ms01 (`PATCH /admin/usuarios/{id}/estado`). ms01 ignora el evento si el usuario no está restringido.
- **Respuesta asíncrona.** El 201 o el 200 confirman que la restricción quedó guardada y su evento en el outbox, no que ms01 ya lo aplicó. El estado llega en el siguiente token: en la VPS tarda alrededor de un segundo.
- **`ocurridoEn` en UTC con `Z` y microsegundos.** ms01 descarta los eventos más viejos que el último cambio de estado del usuario, y truncar la hora podría dejar un evento apenas antes de ese cambio.
- **Campos extra en el sobre** (`horas`, `venceEn`, `origen`, `actorId`): ms01 solo lee `usuarioId`, `motivo` y `ocurridoEn`. Los opcionales sin valor no viajan.
- **`origen`**: `MANUAL` (desde la API) o `AUTOMATICA`, que usará la regla de volumen anómalo (S6-07, AUD-173) al llamar a `restricciones.restringir(..., origen=AUTOMATICA)`.

## Pruebas

- Unitarias (`cumplimiento/tests`): servicio (validaciones, una vigente, carrera, levantar con y sin restricción, sobre plano del contrato), API (roles, 401/403/400/404/409, CSRF), publicador (exchange, clave, confirms, orden, lote, fallo parcial, reenvío) y bucle del comando (reconexión). 99 pruebas en total, cobertura del 99 %.
- Las migraciones se probaron con SQLite. Con PostgreSQL se prueban en la VPS, donde las aplica el web al desplegar.
- De punta a punta en la VPS: `pruebas/restriccion_punta_a_punta.sh` (ver la sección siguiente).

## Prueba de punta a punta en la VPS

```bash
cd ~/ms09-AuditoriaCumplimiento   # o cualquier copia del repo en la VPS
ADMIN_CORREO=... ADMIN_CLAVE=... INV_CORREO=... INV_CLAVE=... \
  bash pruebas/restriccion_punta_a_punta.sh
```

El script restringe, espera a que el siguiente token salga con `OPERACIONES_RESTRINGIDAS`, comprueba que ms04 responde 403 `SIN_PERMISO`, levanta la restricción, espera `ACTIVO`, comprueba que ms04 ya no frena la orden (la cancela si la creó) y reenvía el `UsuarioRestringido` con el mismo `eventId`: el usuario debe seguir `ACTIVO` y el log de ms01 debe decir `REPETIDO`.

## Orden de despliegue

1. inf04 (`ms09-publicador` y `MS09_MIGRAR`). El CD de ms09 recrea `ms09-publicador`, así que este servicio tiene que estar antes en el compose de la VPS.
2. ms09.
3. FrontEnd.

#!/bin/sh
# Entrypoint de ms09. Aplica las migraciones (restricciones y outbox en db01,
# bd_cumplimiento) y luego ejecuta el comando recibido: gunicorn (web), el consumidor
# de auditoría o el publicador del outbox.
set -e

# Solo el servidor web migra, para no correr migraciones en paralelo desde los otros
# contenedores. Se activa con MS09_MIGRAR=1 (lo pone el servicio web en inf04).
if [ "${MS09_MIGRAR:-0}" = "1" ]; then
  echo "ms09: aplicando migraciones…"
  python manage.py migrate --noinput
fi

exec "$@"

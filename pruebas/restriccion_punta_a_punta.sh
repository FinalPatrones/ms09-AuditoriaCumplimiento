#!/usr/bin/env bash
# Prueba de punta a punta de la restricción (S5-16): ms09 → /critico → ms01 → token → ms04.
#
#   restringir (ms09) → ms01 pasa al usuario a OPERACIONES_RESTRINGIDAS → el token nuevo lo
#   dice → ms04 rechaza la orden (403 SIN_PERMISO) → levantar (ms09) → ACTIVO → ms04 acepta
#   → [en la VPS] reenviar el UsuarioRestringido con el mismo eventId → el inbox de ms01 lo
#   descarta y el usuario sigue ACTIVO.
#
# Uso (mejor en la VPS, para que corra también el paso del duplicado):
#   ADMIN_CORREO=admin@... ADMIN_CLAVE=... INV_CORREO=inv@... INV_CLAVE=... \
#     ./pruebas/restriccion_punta_a_punta.sh
#
# Variables:
#   BASE_URL     https://accionesud.online (la cookie de refresco es Secure: usar HTTPS)
#   MS08_URL     http://127.0.0.1:8108. El código MFA sale por el canal de MS01_MFA_CANAL
#                (hoy correo). Con ms08 en modo simulado se lee de su buzón por el correo;
#                con Resend real, el script pide el código que llegó al correo.
#   ADMIN_TEL, INV_TEL   solo si MS01_MFA_CANAL es sms o whatsapp (teléfonos E.164).
#   HORAS        duración de la restricción (2 a 24, por defecto 2).
#   MS09_CONTENEDOR      acciones-ud-ms09 (para el paso del duplicado con docker exec).
#
# Necesita curl y python3. Deja al inversionista ACTIVO al terminar (también si falla).
set -euo pipefail

BASE_URL=${BASE_URL:-https://accionesud.online}
MS08_URL=${MS08_URL:-http://127.0.0.1:8108}
HORAS=${HORAS:-2}
MS09_CONTENEDOR=${MS09_CONTENEDOR:-acciones-ud-ms09}
ESPERA_MAXIMA=${ESPERA_MAXIMA:-40}
: "${ADMIN_CORREO:?falta ADMIN_CORREO}" "${ADMIN_CLAVE:?falta ADMIN_CLAVE}"
: "${INV_CORREO:?falta INV_CORREO}" "${INV_CLAVE:?falta INV_CLAVE}"

TMP=$(mktemp -d)
trap 'limpiar' EXIT
ADMIN_JAR="$TMP/admin.cookies"
INV_JAR="$TMP/inv.cookies"
RESTRINGIDO=0
ORDEN_ID=""

ok()   { printf '  \033[32m✔\033[0m %s\n' "$*"; }
paso() { printf '\n\033[1m%s\033[0m\n' "$*"; }
falla() { printf '  \033[31m✘ %s\033[0m\n' "$*" >&2; exit 1; }

# json CAMPO < cuerpo  →  valor (vacío si falta). CAMPO admite puntos: restriccion.id
json() {
  python3 -c '
import json, sys
try:
    v = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
for k in sys.argv[1].split("."):
    v = v.get(k) if isinstance(v, dict) else None
print("" if v is None else (json.dumps(v) if isinstance(v, (dict, list)) else v))' "$1"
}

# Campo del payload de un JWT, sin verificar la firma (solo para mostrar).
claim() {
  python3 -c '
import base64, json, sys
p = sys.argv[1].split(".")[1]
print(json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4))).get(sys.argv[2], ""))' "$1" "$2"
}

# peticion METODO RUTA TOKEN [CUERPO]  →  deja el estado en $ESTADO y el cuerpo en $CUERPO
peticion() {
  local args=(-sS -o "$TMP/cuerpo" -w '%{http_code}' -X "$1" "$BASE_URL$2" -H 'Content-Type: application/json')
  [ -n "$3" ] && args+=(-H "Authorization: Bearer $3")
  [ $# -ge 4 ] && args+=(--data "$4")
  ESTADO=$(curl "${args[@]}")
  CUERPO=$(cat "$TMP/cuerpo")
}

# El código sale por el canal de MS01_MFA_CANAL (hoy correo, por Resend). En modo simulado
# de ms08 se lee del buzón; con Resend real, se pide el que llegó al correo.
codigo_mfa() {  # correo teléfono canal
  local codigo="" destino="$1"
  [ "$3" = correo ] || destino="$2"
  if [ -n "$destino" ]; then
    sleep 1
    codigo=$(curl -fsS --get --data-urlencode "destino=$destino" "$MS08_URL/interno/envios/simulados" 2>/dev/null \
      | python3 -c 'import json,re,sys
try:
    m = re.search(r"\b(\d{6})\b", json.load(sys.stdin)[0]["texto"]); print(m.group(1) if m else "")
except Exception:
    print("")' || true)
  fi
  if [ -z "$codigo" ]; then
    read -r -p "  Código MFA que llegó por $3 a $1: " codigo </dev/tty
  fi
  printf '%s' "$codigo"
}

iniciar_sesion() {  # correo clave teléfono jar  →  access token
  local estado
  estado=$(curl -sS -o "$TMP/login" -w '%{http_code}' -c "$4" -X POST "$BASE_URL/api/auth/login" \
    -H 'Content-Type: application/json' \
    --data "$(python3 -c 'import json,sys; print(json.dumps({"correo": sys.argv[1], "contrasena": sys.argv[2]}))' "$1" "$2")")
  [ "$estado" = 202 ] || falla "login de $1: HTTP $estado $(cat "$TMP/login")"
  local codigo canal
  canal=$(json canal < "$TMP/login")
  codigo=$(codigo_mfa "$1" "$3" "${canal:-correo}")
  estado=$(curl -sS -o "$TMP/mfa" -w '%{http_code}' -b "$4" -c "$4" -X POST "$BASE_URL/api/auth/mfa/verificar" \
    -H 'Content-Type: application/json' --data "{\"correo\":\"$1\",\"codigo\":\"$codigo\"}")
  [ "$estado" = 200 ] || falla "MFA de $1: HTTP $estado $(cat "$TMP/mfa")"
  json accessToken < "$TMP/mfa"
}

refrescar() {  # jar → access token nuevo (rota la cookie: siempre leer y escribir el jar)
  local estado
  estado=$(curl -sS -o "$TMP/refresco" -w '%{http_code}' -b "$1" -c "$1" -X POST "$BASE_URL/api/auth/token/refrescar")
  [ "$estado" = 200 ] || falla "refresco: HTTP $estado $(cat "$TMP/refresco")"
  json accessToken < "$TMP/refresco"
}

esperar_estado() {  # estado esperado  →  deja el token nuevo en $INV_TOKEN
  local inicio=$SECONDS estado=""
  while [ $((SECONDS - inicio)) -lt "$ESPERA_MAXIMA" ]; do
    INV_TOKEN=$(refrescar "$INV_JAR")
    estado=$(claim "$INV_TOKEN" estado)
    if [ "$estado" = "$1" ]; then
      ok "ms01 aplicó el evento: el token nuevo trae estado=$estado ($((SECONDS - inicio)) s)"
      return 0
    fi
    sleep 3  # /api/auth/ tiene límite de 30 peticiones por minuto (zona acciones_auth)
  done
  falla "después de ${ESPERA_MAXIMA}s el token sigue con estado=$estado (esperado $1)"
}

crear_orden() {  # LIMIT de compra de 1 AAPL muy por debajo del mercado: no se ejecuta.
  peticion POST /api/ordenes "$INV_TOKEN" \
    '{"ticker":"AAPL","lado":"COMPRA","tipo":"LIMIT","cantidad":1,"precioLimite":1.00,"confirmarEncolado":true}'
}

limpiar() {
  set +e
  if [ -n "$ORDEN_ID" ] && [ -n "${INV_TOKEN:-}" ]; then
    peticion POST "/api/ordenes/$ORDEN_ID/cancelar" "$INV_TOKEN" '{}'
  fi
  if [ "$RESTRINGIDO" = 1 ] && [ -n "${ADMIN_TOKEN:-}" ]; then
    echo "  (limpieza) levantando la restricción que quedó abierta"
    peticion POST "/api/cumplimiento/usuarios/$USUARIO_ID/levantar-restriccion" "$ADMIN_TOKEN" \
      '{"motivo":"Limpieza de la prueba de punta a punta"}'
  fi
  rm -rf "$TMP"
}

paso "0. Sesiones"
ADMIN_TOKEN=$(iniciar_sesion "$ADMIN_CORREO" "$ADMIN_CLAVE" "${ADMIN_TEL:-}" "$ADMIN_JAR")
ok "administrador (roles: $(claim "$ADMIN_TOKEN" roles))"
INV_TOKEN=$(iniciar_sesion "$INV_CORREO" "$INV_CLAVE" "${INV_TEL:-}" "$INV_JAR")
USUARIO_ID=$(claim "$INV_TOKEN" sub)
ok "inversionista $USUARIO_ID (estado: $(claim "$INV_TOKEN" estado))"
[ "$(claim "$INV_TOKEN" estado)" = ACTIVO ] || falla "el inversionista debe empezar ACTIVO"

paso "1. Restringir en ms09 (POST /api/cumplimiento/usuarios/{id}/restringir)"
peticion POST "/api/cumplimiento/usuarios/$USUARIO_ID/restringir" "$ADMIN_TOKEN" \
  "{\"motivo\":\"Prueba de punta a punta S5-16\",\"horas\":$HORAS}"
[ "$ESTADO" = 201 ] || falla "restringir: HTTP $ESTADO $CUERPO"
RESTRINGIDO=1
EVENTO_RESTRICCION=$(json eventoRestriccion <<<"$CUERPO")
ok "201: restricción de $HORAS h, vence $(json venceEn <<<"$CUERPO"); evento $EVENTO_RESTRICCION en el outbox"

paso "2. El token viejo queda revocado y el siguiente sale restringido"
VIEJO=$INV_TOKEN
esperar_estado OPERACIONES_RESTRINGIDAS
peticion GET /api/ordenes "$VIEJO"
[ "$ESTADO" = 401 ] && ok "el access token anterior ya no sirve (401)" \
  || echo "  · el token anterior respondió $ESTADO (ms01 lo revoca; auth_request puede tenerlo en caché unos segundos)"

paso "3. ms04 rechaza la orden"
crear_orden
[ "$ESTADO" = 403 ] || falla "se esperaba 403 y ms04 respondió $ESTADO $CUERPO"
[ "$(json codigo <<<"$CUERPO")" = SIN_PERMISO ] || falla "403 sin el código SIN_PERMISO: $CUERPO"
ok "403 SIN_PERMISO: $(json detail <<<"$CUERPO")"

paso "4. Levantar en ms09 (POST /api/cumplimiento/usuarios/{id}/levantar-restriccion)"
peticion POST "/api/cumplimiento/usuarios/$USUARIO_ID/levantar-restriccion" "$ADMIN_TOKEN" \
  '{"motivo":"Investigación cerrada: prueba de punta a punta"}'
[ "$ESTADO" = 200 ] || falla "levantar: HTTP $ESTADO $CUERPO"
RESTRINGIDO=0
ok "200: evento $(json eventId <<<"$CUERPO") en el outbox"
esperar_estado ACTIVO

paso "5. ms04 vuelve a aceptar la orden"
crear_orden
case "$ESTADO" in
  201) ORDEN_ID=$(json id <<<"$CUERPO"); ok "201: orden $ORDEN_ID ($(json estado <<<"$CUERPO")); se cancela al terminar" ;;
  409|422|503) ok "$ESTADO $(json codigo <<<"$CUERPO"): ya no la frena la restricción (fondos, mercado o dependencias)" ;;
  *) falla "ms04 respondió $ESTADO $CUERPO" ;;
esac

paso "6. Evento duplicado (inbox de ms01)"
if command -v docker >/dev/null && docker inspect "$MS09_CONTENEDOR" >/dev/null 2>&1; then
  docker exec "$MS09_CONTENEDOR" python manage.py reenviar_evento "$EVENTO_RESTRICCION"
  sleep 6
  INV_TOKEN=$(refrescar "$INV_JAR")
  [ "$(claim "$INV_TOKEN" estado)" = ACTIVO ] || falla "el duplicado volvió a restringir al usuario"
  ok "se reenvió UsuarioRestringido $EVENTO_RESTRICCION con el mismo eventId y el usuario sigue ACTIVO"
  echo "  · en el log de ms01 debe aparecer: Evento UsuarioRestringido $EVENTO_RESTRICCION: REPETIDO"
  echo "    docker logs acciones-ud-ms01 2>&1 | grep $EVENTO_RESTRICCION"
else
  echo "  · omitido: corre el script en la VPS (necesita docker exec en $MS09_CONTENEDOR)"
fi

printf '\n\033[32mRESTRICCIÓN DE PUNTA A PUNTA OK\033[0m\n'

#!/usr/bin/env bash
# Prueba de LECTURA de S7-06 (restricciÃ³n de datos sensibles en auditorÃ­a).
#
# Inicia sesiÃ³n como oficial de cumplimiento y como administrador, consulta
# /api/auditoria/eventos y /api/auditoria/ordenes/{id}/traza, y comprueba que de los datos
# personales del usuario solo se expone la CÃ‰DULA (numeroDocumento); que el resto de PII y
# los secretos salen como "***"; y que ambos roles reciben el mismo contrato restringido
# (datosCompletos=false, datoPersonalVisible=cedula). El otro rol recibe 403 (RBAC).
#
# Es SOLO DE LECTURA: no crea, edita ni borra nada en el servidor ni en las bases de datos.
#
# Uso (las credenciales se pasan por entorno; no van en el script):
#   OFICIAL_CORREO=... OFICIAL_CLAVE=... ADMIN_CORREO=... ADMIN_CLAVE=... \
#     BASE_URL=https://accionesud.online ./pruebas/restriccion_datos_sensibles.sh
#
# Variables:
#   BASE_URL   base de inf01 (por defecto https://accionesud.online).
#   OFICIAL_CORREO / OFICIAL_CLAVE   usuario con rol OFICIAL_CUMPLIMIENTO (sin MFA).
#   ADMIN_CORREO   / ADMIN_CLAVE     usuario con rol ADMINISTRADOR (sin MFA).
#   ORDEN_ID   (opcional) una orden con eventos para probar tambiÃ©n la traza.
#
# Necesita curl y python3. Pensado para correr dentro de la VPS o contra la URL pÃºblica.
set -euo pipefail

BASE_URL=${BASE_URL:-https://accionesud.online}
: "${OFICIAL_CORREO:?falta OFICIAL_CORREO}" "${OFICIAL_CLAVE:?falta OFICIAL_CLAVE}"
: "${ADMIN_CORREO:?falta ADMIN_CORREO}" "${ADMIN_CLAVE:?falta ADMIN_CLAVE}"
ORDEN_ID=${ORDEN_ID:-}

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
FALLOS=0

ok()    { printf '  \033[32mâœ”\033[0m %s\n' "$*"; }
info()  { printf '    %s\n' "$*"; }
paso()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
mal()   { printf '  \033[31mâœ˜ %s\033[0m\n' "$*" >&2; FALLOS=$((FALLOS + 1)); }

# json CLAVE < cuerpo  (CLAVE admite puntos: identificacion.numeroDocumento).
# Los booleanos salen como true/false (JSON), no como True/False (repr de Python).
json() {
  python3 -c '
import json, sys
try: v = json.load(sys.stdin)
except ValueError: sys.exit(0)
for k in sys.argv[1].split("."):
    v = v.get(k) if isinstance(v, dict) else None
if v is None: print("")
elif isinstance(v, bool): print("true" if v else "false")
elif isinstance(v, (dict, list)): print(json.dumps(v))
else: print(v)' "$1"
}

# claim TOKEN CAMPO  â†’ campo del payload del JWT (sin verificar la firma, solo para mostrar)
claim() {
  python3 -c '
import base64, json, sys
p = sys.argv[1].split(".")[1]
print(json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4))).get(sys.argv[2], ""))' "$1" "$2"
}

# iniciar_sesion CORREO CLAVE  â†’ access token. Los usuarios de prueba no tienen MFA: el
# login responde 200 con la sesiÃ³n. Si el servidor pidiera MFA (202), se avisa y se aborta.
iniciar_sesion() {
  local correo="$1" clave="$2" estado cuerpo
  cuerpo=$(python3 -c 'import json,sys; print(json.dumps({"correo": sys.argv[1], "contrasena": sys.argv[2]}))' "$correo" "$clave")
  estado=$(curl -sS -o "$TMP/login" -w '%{http_code}' -X POST "$BASE_URL/api/auth/login" \
    -H 'Content-Type: application/json' --data "$cuerpo")
  case "$estado" in
    200) json accessToken < "$TMP/login" ;;
    202) mal "el usuario $correo exige MFA (HTTP 202); se necesita uno sin MFA"; echo '' ;;
    *)   mal "login de $correo: HTTP $estado $(cat "$TMP/login")"; echo '' ;;
  esac
}

# pedir TOKEN RUTA  â†’ deja estado en $ESTADO y cuerpo en $CUERPO
pedir() {
  ESTADO=$(curl -sS -o "$TMP/r" -w '%{http_code}' "$BASE_URL$2" -H "Authorization: Bearer $1")
  CUERPO=$(cat "$TMP/r")
}

# Comprueba el contrato restringido en un objeto "evento" de UsuarioRegistrado.
verificar_evento() {  # verificar_evento ETIQUETA  < evento.json
  python3 - "$1" <<'PY'
import json, sys
etq = sys.argv[1]
raw = sys.stdin.read().strip()
try:
    e = json.loads(raw)
except Exception:
    print("CEDULA=(sin dato)"); print("PROBLEMAS=ninguno"); sys.exit(0)
ident = e.get("identificacion") if isinstance(e.get("identificacion"), dict) else {}
cedula = ident.get("numeroDocumento")
problemas = []
# La cÃ©dula debe verse (si el evento la trae).
if "identificacion" in e and not cedula:
    problemas.append("no se ve la cÃ©dula (numeroDocumento)")
# El resto de PII y los secretos deben estar ocultos.
for campo in ("correo", "nombre", "apellido", "telefono", "contrasena", "password", "token", "direccion"):
    if campo in e and e[campo] not in (None, "***"):
        problemas.append(f"{campo} no estÃ¡ oculto: {e[campo]!r}")
if isinstance(ident.get("tipoDocumento"), str) and ident["tipoDocumento"] not in ("***",):
    problemas.append(f"tipoDocumento no estÃ¡ oculto: {ident['tipoDocumento']!r}")
print(f"CEDULA={cedula}")
print("PROBLEMAS=" + ("; ".join(problemas) if problemas else "ninguno"))
PY
}

probar_rol() {  # probar_rol ETIQUETA TOKEN
  local etq="$1" token="$2"
  [ -n "$token" ] || { mal "[$etq] sin token, se omite"; return; }
  # Primero intenta con UsuarioRegistrado (trae PII del usuario); si no hay, usa la lista general.
  pedir "$token" "/api/auditoria/eventos?tipo=UsuarioRegistrado&limite=5"
  if [ "$ESTADO" = 200 ] && [ "$(json eventos <<<"$CUERPO")" = "[]" ]; then
    info "[$etq] sin UsuarioRegistrado; se consulta la lista general"
    pedir "$token" "/api/auditoria/eventos?limite=5"
  fi
  [ "$ESTADO" = 200 ] || { mal "[$etq] /auditoria/eventos: HTTP $ESTADO $CUERPO"; return; }
  local completos visible
  completos=$(json datosCompletos <<<"$CUERPO")
  visible=$(json datoPersonalVisible <<<"$CUERPO")
  info "[$etq] datosCompletos=$completos Â· datoPersonalVisible=$visible"
  [ "$completos" = false ] && ok "[$etq] datosCompletos=false (datos personales restringidos)" \
    || mal "[$etq] se esperaba datosCompletos=false y llegÃ³ '$completos' (Â¿servidor con la versiÃ³n previa a S7-06?)"
  [ "$visible" = cedula ] && ok "[$etq] datoPersonalVisible=cedula" \
    || mal "[$etq] se esperaba datoPersonalVisible=cedula y llegÃ³ '$visible'"
  local primero
  primero=$(python3 -c '
import json, sys
raw = sys.stdin.read().strip()
try: d = json.loads(raw)
except Exception: print(""); sys.exit(0)
evs = d.get("eventos") or []
e = evs[0].get("evento") if evs else None
print(json.dumps(e) if e else "")' <<<"$CUERPO")
  if [ -n "$primero" ]; then
    local salida
    salida=$(verificar_evento "$etq" <<<"$primero")
    info "[$etq] $(grep CEDULA <<<"$salida")"
    if grep -q 'PROBLEMAS=ninguno' <<<"$salida"; then
      ok "[$etq] solo la cÃ©dula visible; el resto de PII y secretos ocultos"
    else
      mal "[$etq] $(grep PROBLEMAS <<<"$salida")"
    fi
  else
    info "[$etq] sin eventos UsuarioRegistrado para inspeccionar el payload"
  fi
}

paso "0. Sesiones (sin MFA)"
OFICIAL_TOKEN=$(iniciar_sesion "$OFICIAL_CORREO" "$OFICIAL_CLAVE")
[ -n "$OFICIAL_TOKEN" ] && ok "oficial de cumplimiento (roles: $(claim "$OFICIAL_TOKEN" roles))"
ADMIN_TOKEN=$(iniciar_sesion "$ADMIN_CORREO" "$ADMIN_CLAVE")
[ -n "$ADMIN_TOKEN" ] && ok "administrador (roles: $(claim "$ADMIN_TOKEN" roles))"

paso "1. Oficial de cumplimiento: solo la cÃ©dula, el resto oculto (S7-06)"
probar_rol OFICIAL "$OFICIAL_TOKEN"

paso "2. Administrador: mismo contrato restringido"
probar_rol ADMIN "$ADMIN_TOKEN"

if [ -n "$ORDEN_ID" ] && [ -n "$OFICIAL_TOKEN" ]; then
  paso "3. Traza de la orden $ORDEN_ID (tambiÃ©n restringida)"
  pedir "$OFICIAL_TOKEN" "/api/auditoria/ordenes/$ORDEN_ID/traza"
  if [ "$ESTADO" = 200 ]; then
    info "datosCompletos=$(json datosCompletos <<<"$CUERPO") Â· datoPersonalVisible=$(json datoPersonalVisible <<<"$CUERPO")"
    [ "$(json datosCompletos <<<"$CUERPO")" = false ] && ok "traza restringida" \
      || mal "la traza no vino restringida"
  else
    info "traza: HTTP $ESTADO (404 si la orden no tiene eventos)"
  fi
fi

paso "4. RBAC: ningÃºn otro rol consulta (control de acceso intacto)"
echo "    (verificar con un token sin OFICIAL_CUMPLIMIENTO ni ADMINISTRADOR â†’ 403; opcional)"

echo
if [ "$FALLOS" -eq 0 ]; then
  printf '\033[32mRESTRICCIÃ“N DE DATOS SENSIBLES OK (solo se expone la cÃ©dula)\033[0m\n'
else
  printf '\033[31m%d comprobaciÃ³n(es) fallida(s)\033[0m\n' "$FALLOS"
  echo "Si el servidor aÃºn corre la versiÃ³n previa a S7-06, el oficial verÃ¡ los datos completos"
  echo "(datosCompletos=true) y estas comprobaciones fallarÃ¡n hasta desplegar el cambio."
  exit 1
fi

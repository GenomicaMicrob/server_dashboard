#!/usr/bin/env bash
# Instala o actualiza el panel en ESTE servidor (Ubuntu/Debian). Ejecutar con sudo desde la carpeta del proyecto.
# Uso: sudo deploy/install.sh [carpeta_de_homes]     (por defecto /home)
# Es idempotente: si ya está instalado, actualiza el código y conserva /etc/server-dashboard.env.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Ejecuta con sudo: sudo $0" >&2; exit 1; }
cd "$(dirname "$0")/.."

DEST=/opt/server-dashboard
ENVF=/etc/server-dashboard.env
UNIT=biobacter-dashboard
USERS_ROOT="${1:-/home}"

echo "==> Instalando dependencias del sistema"
apt-get update -qq
apt-get install -y python3-venv quota openssl

echo "==> Copiando el panel a $DEST"
mkdir -p "$DEST"
cp -r app.py static requirements.txt "$DEST/"
[[ -d "$DEST/venv" ]] || python3 -m venv "$DEST/venv"
"$DEST/venv/bin/pip" install -q -r "$DEST/requirements.txt"

NEWPASS=""
if [[ ! -f "$ENVF" ]]; then
  echo "==> Creando $ENVF"
  NEWPASS="$(openssl rand -base64 18)"
  umask 077
  printf 'DASH_USER=admin\nDASH_PASS=%s\nDASH_USERS_ROOT=%s\n' "$NEWPASS" "$USERS_ROOT" > "$ENVF"
  chmod 600 "$ENVF"
else
  echo "==> $ENVF ya existe: no se toca"
fi

echo "==> Registrando y arrancando el servicio"
cp "deploy/$UNIT.service" "/etc/systemd/system/$UNIT.service"
systemctl daemon-reload
systemctl enable "$UNIT" >/dev/null
systemctl restart "$UNIT"
sleep 1
systemctl is-active "$UNIT"

echo
echo "Listo. El panel escucha solo en 127.0.0.1:8080; entra por túnel SSH desde tu equipo:"
echo "  ssh -p <puerto> -L 8080:127.0.0.1:8080 <usuario>@<servidor>   y abre http://localhost:8080"
if [[ -n "$NEWPASS" ]]; then
  echo
  echo "Usuario del panel: admin"
  echo "Contraseña:        $NEWPASS   (guárdala; también está en $ENVF)"
  echo "Carpeta de homes:  $USERS_ROOT   (cámbiala con DASH_USERS_ROOT en $ENVF)"
fi

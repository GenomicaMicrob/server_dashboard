#!/usr/bin/env bash
# Sube el panel al servidor, lo copia a /opt/server-dashboard y reinicia el servicio.
# Uso: deploy/deploy.sh        (añade --pip para reinstalar dependencias)
set -euo pipefail
cd "$(dirname "$0")/.."

# Host y puerto viven en deploy/deploy.env (no va al repositorio; ver deploy/deploy.env.example)
[[ -f deploy/deploy.env ]] && source deploy/deploy.env
: "${DEPLOY_HOST:?Define DEPLOY_HOST (usuario@servidor) en deploy/deploy.env}"
HOST="$DEPLOY_HOST"
PORT="${DEPLOY_PORT:-22}"
DEST=/opt/server-dashboard
TMP=/tmp/server-dashboard-upload
SSHO=(-p "$PORT" -o ControlMaster=auto -o ControlPath=/tmp/dash-deploy-%C -o ControlPersist=60)

PIP=""
[[ "${1:-}" == "--pip" ]] && PIP="$DEST/venv/bin/pip install -r $DEST/requirements.txt &&"

echo "==> Subiendo archivos a $HOST"
ssh "${SSHO[@]}" "$HOST" "rm -rf $TMP && mkdir -p $TMP"
scp -P "$PORT" -o ControlMaster=auto -o ControlPath=/tmp/dash-deploy-%C -o ControlPersist=60 \
  -r app.py static requirements.txt "$HOST:$TMP/"

echo "==> Copiando a $DEST y reiniciando (pedirá la contraseña sudo)"
ssh -t "${SSHO[@]}" "$HOST" "sudo bash -c '$PIP cp -r $TMP/app.py $TMP/static $TMP/requirements.txt $DEST/ && systemctl restart biobacter-dashboard && sleep 1 && systemctl is-active biobacter-dashboard' && rm -rf $TMP"
echo "==> Listo. Recarga el navegador con Cmd+Shift+R."

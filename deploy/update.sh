#!/usr/bin/env bash
# Update a server set up with install.sh to the newest code on its branch.
#
#   sudo bash /opt/decision-intelligence/deploy/update.sh
set -euo pipefail

APP_DIR=/opt/decision-intelligence
as_app() { sudo -u app -H "$@"; }

[[ $EUID -eq 0 ]] || { echo "Run as root (sudo)." >&2; exit 1; }
cd "$APP_DIR"
as_app git pull -q --ff-only

# A fresh backup first, in case a migration goes wrong.
install -d -o postgres -g postgres -m 700 /var/backups/sils
sudo -u postgres "$APP_DIR/deploy/backup.sh"

cd "$APP_DIR/backend"
as_app .venv/bin/pip install -q -r requirements.txt -r requirements-embeddings.txt
as_app .venv/bin/alembic upgrade head
# The services run offline; fetch the embedding model if EMBEDDING_MODEL changed.
as_app .venv/bin/python -c 'from app.core.config import get_settings
from sentence_transformers import SentenceTransformer
SentenceTransformer(get_settings().embedding_model, device="cpu")'
cd "$APP_DIR/frontend"
as_app npm ci --no-audit --no-fund
as_app npm run build

cp "$APP_DIR"/deploy/{decision-intelligence,sils-worker}.service \
  "$APP_DIR"/deploy/sils-backup.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl restart decision-intelligence sils-worker
# Refresh the Prometheus config and dashboard if monitoring is installed.
[[ ! -d /etc/grafana ]] || bash "$APP_DIR/deploy/install-monitoring.sh"
echo "Updated to $(as_app git -C "$APP_DIR" log -1 --format='%h %s')"

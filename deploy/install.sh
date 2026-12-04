#!/usr/bin/env bash
# Set up SilS on a fresh Ubuntu 24.04 server (x86 or ARM), or bring one up to
# date. Safe to run again: existing secrets, data and settings are kept.
#
#   sudo DOMAIN=sils.example.com bash deploy/install.sh [--with-monitoring]
#
# DOMAIN can be <ip-with-dashes>.sslip.io when you have no domain.
# Optional: REPO_URL and BRANCH choose what to install. --with-monitoring
# also installs Prometheus and Grafana (see docs/monitoring.md).
set -euo pipefail

APP_DIR=/opt/decision-intelligence
APP_USER=app
REPO_URL="${REPO_URL:-https://github.com/WhiteHacker000/SLOTH_INTELLIGENCE_SYSTEM.git}"
BRANCH="${BRANCH:-main}"
DOMAIN="${DOMAIN:-}"
ENV_FILE="$APP_DIR/.env"
DB=decision_intelligence
FETCH_EMBEDDINGS='from app.core.config import get_settings
from sentence_transformers import SentenceTransformer
SentenceTransformer(get_settings().embedding_model, device="cpu")'
MONITORING=""
for arg in "$@"; do
  case $arg in
    --with-monitoring) MONITORING=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

step() { printf '\n==> %s\n' "$*"; }
as_app() { sudo -u "$APP_USER" -H "$@"; }

[[ $EUID -eq 0 ]] || { echo "Run as root (sudo)." >&2; exit 1; }
[[ $DOMAIN =~ ^[A-Za-z0-9.-]+$ ]] || {
  echo "Set DOMAIN, for example DOMAIN=sils.example.com" >&2
  exit 1
}

# .env helpers. Values are never printed.
env_get() { grep -E "^$1=" "$ENV_FILE" | tail -n 1 | cut -d= -f2- || true; }
env_set() {
  if grep -qE "^$1=" "$ENV_FILE"; then
    sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"
  else
    echo "$1=$2" >> "$ENV_FILE"
  fi
}
env_default() { [[ -n "$(env_get "$1")" ]] || env_set "$1" "$2"; }

step "System packages"
export DEBIAN_FRONTEND=noninteractive
if [[ ! -f /etc/apt/sources.list.d/caddy-stable.list ]]; then
  # Caddy's own repository: Ubuntu's 2.6 can no longer use ZeroSSL, the
  # fallback when Let's Encrypt is unavailable.
  apt-get update -q
  apt-get install -y -q curl gpg
  curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
    | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
    > /etc/apt/sources.list.d/caddy-stable.list
fi
apt-get update -q
apt-get install -y -q git curl ca-certificates python3-venv zstd \
  postgresql postgresql-16-pgvector caddy
if [[ ! $(node --version 2> /dev/null) =~ ^v(2[2-9]|[3-9][0-9])\. ]]; then
  # Ubuntu ships Node 18; the frontend build needs 22.
  curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
  apt-get install -y -q nodejs
fi
command -v ollama > /dev/null || curl -fsSL https://ollama.com/install.sh | sh

# Oracle's images run rpcbind (NFS) on port 111; SilS does not need it.
systemctl disable --now rpcbind.socket rpcbind.service 2> /dev/null || true

step "Swap"
# Gemma, the embedding model and two Python processes need headroom.
if [[ -z $(swapon --show) ]]; then
  fallocate -l 4G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

step "Firewall: SSH, 80 and 443"
if [[ -f /etc/iptables/rules.v4 ]]; then
  # Oracle Cloud images reject everything but SSH in iptables, even once the
  # cloud firewall allows 80 and 443. Their docs advise against ufw.
  for port in 80 443; do
    iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2> /dev/null \
      || iptables -I INPUT -p tcp --dport "$port" -j ACCEPT
  done
  netfilter-persistent save
else
  apt-get install -y -q ufw
  ufw allow OpenSSH && ufw allow 80 && ufw allow 443 && ufw --force enable
fi

step "App user and code ($BRANCH)"
id "$APP_USER" &> /dev/null \
  || useradd --system --create-home --shell /usr/sbin/nologin "$APP_USER"
if [[ ! -d $APP_DIR/.git ]]; then
  install -d -o "$APP_USER" -g "$APP_USER" "$APP_DIR"
  as_app git clone --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
else
  # So a re-run with another REPO_URL (say, a fork's branch, then main) follows it.
  as_app git -C "$APP_DIR" remote set-url origin "$REPO_URL"
  as_app git -C "$APP_DIR" fetch -q origin "$BRANCH"
  as_app git -C "$APP_DIR" checkout -q "$BRANCH"
  as_app git -C "$APP_DIR" pull -q --ff-only origin "$BRANCH"
fi

step "Settings in $ENV_FILE"
[[ -f $ENV_FILE ]] || install -o "$APP_USER" -m 600 "$APP_DIR/.env.example" "$ENV_FILE"
chown "$APP_USER" "$ENV_FILE"
chmod 600 "$ENV_FILE"
env_set APP_ENV production
env_set LOG_FORMAT json
env_set PUBLIC_URL "https://$DOMAIN"
env_set APP_URL "https://$DOMAIN"
env_default ADMIN_API_KEY "$(openssl rand -hex 24)"
env_default TOKEN_ENCRYPTION_KEY \
  "$(python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"

step "Database"
sql() { sudo -u postgres psql -tAc "$1"; }
if [[ -z $(sql "SELECT 1 FROM pg_roles WHERE rolname='$DB'") ]]; then
  password=$(openssl rand -hex 16)
  # Through stdin, so the password never shows in the process list.
  sudo -u postgres psql -q <<< "CREATE ROLE $DB LOGIN PASSWORD '$password';"
  env_set DATABASE_URL "postgresql+psycopg://$DB:$password@localhost:5432/$DB"
  unset password
fi
[[ -n $(sql "SELECT 1 FROM pg_database WHERE datname='$DB'") ]] \
  || sudo -u postgres createdb -O "$DB" "$DB"
sudo -u postgres psql -q -d "$DB" -c "CREATE EXTENSION IF NOT EXISTS vector;"

step "Backend"
cd "$APP_DIR/backend"
[[ -d .venv ]] || as_app python3 -m venv .venv
as_app .venv/bin/pip install -q --upgrade pip
as_app .venv/bin/pip install -q -r requirements.txt
# CPU-only PyTorch is about 200 MB instead of 2 GB.
as_app .venv/bin/pip install -q torch --index-url https://download.pytorch.org/whl/cpu
as_app .venv/bin/pip install -q -r requirements-embeddings.txt
as_app .venv/bin/alembic upgrade head
# Download the embedding model now; the services then run with
# HF_HUB_OFFLINE=1 instead of checking Hugging Face on every start.
as_app .venv/bin/python -c "$FETCH_EMBEDDINGS"

step "Frontend"
cd "$APP_DIR/frontend"
as_app npm ci --no-audit --no-fund
as_app npm run build

model=$(env_get GEMMA_MODEL)
step "Model (${model:=gemma3:4b})"
systemctl enable --now ollama
ollama pull "$model"

step "Services"
cp "$APP_DIR"/deploy/{decision-intelligence,sils-worker}.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable decision-intelligence sils-worker
systemctl restart decision-intelligence sils-worker
sed "s/your-domain.example/$DOMAIN/" "$APP_DIR/deploy/Caddyfile" > /etc/caddy/Caddyfile
systemctl reload-or-restart caddy

step "Nightly backups"
# backup.sh runs as postgres, which cannot create folders under /var/backups.
install -d -o postgres -g postgres -m 700 /var/backups/sils
cp "$APP_DIR"/deploy/sils-backup.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now sils-backup.timer

if [[ -n $MONITORING ]]; then
  step "Monitoring"
  bash "$APP_DIR/deploy/install-monitoring.sh"
fi

step "Checking"
status=""
for _ in $(seq 1 60); do
  status=$(curl -fs http://127.0.0.1:8000/api/v1/health/ready || true)
  [[ -n $status ]] && break
  sleep 2
done
echo "${status:-The backend did not answer; see journalctl -u decision-intelligence}"

missing=()
for key in GITHUB_APP_ID GITHUB_APP_PRIVATE_KEY_PATH GITHUB_WEBHOOK_SECRET \
  GITHUB_APP_CLIENT_ID GITHUB_APP_CLIENT_SECRET; do
  [[ -n "$(env_get "$key")" ]] || missing+=("$key")
done
cat << EOF

Done: https://$DOMAIN
The admin key is ADMIN_API_KEY in $ENV_FILE (sudo grep ADMIN_API_KEY $ENV_FILE).
EOF
if ((${#missing[@]})); then
  echo "For the GitHub App, add to $ENV_FILE: ${missing[*]}"
  echo "then: systemctl restart decision-intelligence sils-worker"
fi

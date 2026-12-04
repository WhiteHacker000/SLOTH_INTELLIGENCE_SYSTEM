# Deployment

One Ubuntu 24.04 server runs everything: PostgreSQL with pgvector, Ollama with Gemma, the FastAPI backend (which also serves the built frontend), and Caddy for HTTPS. No Docker.

## Server size

At least **8 GB RAM**. Gemma 3 4B uses about 3.5 GB and the embedding model about 1 GB. Without a GPU, answers take about 30–60 seconds.

## 1. System packages

```bash
apt update && apt install -y git python3-venv postgresql postgresql-16-pgvector caddy
curl -fsSL https://ollama.com/install.sh | sh
ollama pull gemma3:4b
ufw allow OpenSSH && ufw allow 80 && ufw allow 443 && ufw --force enable
```

## 2. Database

```bash
DB_PASSWORD=$(openssl rand -hex 16)
sudo -u postgres psql -c "CREATE ROLE decision_intelligence LOGIN PASSWORD '$DB_PASSWORD';"
sudo -u postgres createdb -O decision_intelligence decision_intelligence
sudo -u postgres psql -d decision_intelligence -c "CREATE EXTENSION IF NOT EXISTS vector;"
```

## 3. App

```bash
useradd --system --create-home --shell /usr/sbin/nologin app
git clone https://github.com/WhiteHacker000/SLOTH_INTELLIGENCE_SYSTEM.git /opt/decision-intelligence
cd /opt/decision-intelligence
cp .env.example .env   # set DATABASE_URL with $DB_PASSWORD; GITHUB_TOKEN is optional
echo "ADMIN_API_KEY=$(openssl rand -hex 24)" >> .env   # keep this key to manage repositories
# For GitHub sign-in, also set GITHUB_APP_CLIENT_ID, GITHUB_APP_CLIENT_SECRET,
# PUBLIC_URL and APP_URL (both https://your-domain.example), then:
# For the GitHub App, also set GITHUB_APP_ID, GITHUB_APP_PRIVATE_KEY_PATH and
# GITHUB_WEBHOOK_SECRET; see docs/github-app.md.
echo "TOKEN_ENCRYPTION_KEY=$(python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')" >> .env

cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# CPU-only PyTorch is about 200 MB instead of 2 GB.
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu
.venv/bin/pip install -r requirements-embeddings.txt
.venv/bin/alembic upgrade head
chown -R app:app /opt/decision-intelligence
```

Build the frontend (`npm ci && npm run build` in `frontend/`) on the server with Node 22, or build it locally and copy `frontend/dist` to `/opt/decision-intelligence/frontend/dist`.

## 4. Services

```bash
cp deploy/decision-intelligence.service deploy/sils-worker.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now decision-intelligence sils-worker

cp deploy/Caddyfile /etc/caddy/Caddyfile   # replace your-domain.example first
systemctl reload caddy
```

The backend listens only on `127.0.0.1:8000`; Caddy is the only public entry point. Syncs and extractions run in `sils-worker`, a separate process, so a long extraction never slows down the website. It serves its own metrics on `127.0.0.1:8001`. If it crashes, systemd restarts it and interrupted jobs go back in the queue.

Set `LOG_FORMAT=json` in the server's `.env`. Each request is logged once with its `request_id` (also returned in the `X-Request-ID` header), method, path, status and duration, and every line written while handling it carries the same `request_id`. Webhook lines add `delivery_id` and `event`, and job lines add `job_id` and `job_kind`. To follow one request:

```bash
journalctl -u decision-intelligence -o cat | grep '"request_id": "abc123"'
```

Check `/api/v1/health/ready` to see whether the database, Ollama, embeddings and worker are working.

Prometheus metrics are at `http://127.0.0.1:8000/metrics` on the server. The Caddyfile refuses `/metrics` from outside; keep that line if you change it. See `docs/api-design.md` for the list, and [monitoring.md](monitoring.md) to set up Prometheus and the Grafana dashboard.

## Backups

`deploy/backup.sh` saves a `pg_dump` of the database to `/var/backups/sils` (owner-only, since it holds encrypted GitHub tokens) and keeps the last 7 days. A timer runs it every night at about 03:00:

```bash
cp deploy/sils-backup.service deploy/sils-backup.timer /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now sils-backup.timer
systemctl start sils-backup   # take one now; check it with: journalctl -u sils-backup
```

The backups are on the same disk as the database, so also copy them somewhere else now and then (for example `scp` them to your laptop). CI backs up a test database, restores it and compares every table's row count on each pull request (`deploy/check-backup.sh`).

### Restoring a backup

`deploy/restore.sh` restores into a new database and refuses to overwrite one that exists. To replace the live database:

```bash
systemctl stop decision-intelligence
sudo -u postgres /opt/decision-intelligence/deploy/restore.sh /var/backups/sils/<file>.dump decision_intelligence_restored
sudo -u postgres psql -c "ALTER DATABASE decision_intelligence RENAME TO decision_intelligence_old" \
  -c "ALTER DATABASE decision_intelligence_restored RENAME TO decision_intelligence"
systemctl start decision-intelligence
```

Drop `decision_intelligence_old` once the restored copy works.

## Copying an existing database

Importing and extracting a large repository takes hours, so copying a database that already has data is faster:

```bash
# On the machine with the data
pg_dump -Fc decision_intelligence > demo.dump
scp demo.dump root@SERVER:/tmp/

# On the server, before starting the backend
sudo -u postgres pg_restore --no-owner --role=decision_intelligence -d decision_intelligence /tmp/demo.dump
```

## Updating

```bash
cd /opt/decision-intelligence && sudo -u app git pull
sudo -u app backend/.venv/bin/alembic -c backend/alembic.ini upgrade head
systemctl restart decision-intelligence sils-worker
```

## Before sharing the URL

With `ADMIN_API_KEY` set, visitors can browse decisions and ask questions, but importing, syncing and extracting need the key. Enter it in the admin key field on the page. Each visitor IP can ask `QUESTIONS_PER_MINUTE` questions a minute. Import and extract the repositories you want to show before sharing the URL, since extraction takes a few minutes.

With sign-in set up, visitors sign in with GitHub to import and sync, and only people who can push to a repository can extract it. Set the GitHub App's callback URL to `https://your-domain.example/api/v1/auth/callback`. See the [sign-in decision record](decisions/0001-github-sign-in.md) and the checklist in [SECURITY.md](../SECURITY.md).

With the GitHub App set up, set its webhook URL to `https://your-domain.example/api/v1/webhooks/github` and make it public, so maintainers can install it. See [github-app.md](github-app.md).

# Deployment

One Ubuntu 24.04 server runs everything: PostgreSQL with pgvector, Ollama with Gemma, the FastAPI backend (which also serves the built frontend), a separate job worker, and Caddy for HTTPS. No Docker. `deploy/install.sh` sets it all up.

## Server size

At least **8 GB RAM**. Gemma 3 4B uses about 3.5 GB, and the API and the worker each load the 1 GB embedding model. Without a GPU, answers take about 30–60 seconds. x86 and ARM both work; Oracle Cloud's free ARM server (up to 4 cores and 24 GB) is enough.

## 1. Before you start

- A domain pointing at the server, or none: `<ip-with-dashes>.sslip.io` (for example `203-0-113-7.sslip.io`) resolves to the server's IP, and Caddy gets an HTTPS certificate for it.
- Ports 22, 80 and 443 open in the cloud provider's firewall. On Oracle Cloud that is an ingress rule on the subnet's security list; the script opens them in the server's own iptables.

## 2. Install

```bash
git clone https://github.com/WhiteHacker000/SLOTH_INTELLIGENCE_SYSTEM.git
sudo DOMAIN=203-0-113-7.sslip.io bash SLOTH_INTELLIGENCE_SYSTEM/deploy/install.sh --with-monitoring
```

`REPO_URL` and `BRANCH` choose another fork or branch. `--with-monitoring` also installs Prometheus and Grafana; see [monitoring.md](monitoring.md). Run the script again at any time: it keeps existing data, secrets and settings.

It ends by printing `/api/v1/health/ready`. `database: ok` and `worker: running` mean the server works; the site is at `https://DOMAIN`.

### What it does

1. Installs PostgreSQL with pgvector, Caddy, Node 22, Ollama, and 4 GB of swap if there is none.
2. Opens 80 and 443: in iptables on Oracle Cloud images, which block them even when the cloud firewall allows them, and with ufw elsewhere.
3. Creates the `app` user and clones the code to `/opt/decision-intelligence`.
4. Writes `/opt/decision-intelligence/.env` (owner-only) from `.env.example`. It sets `APP_ENV`, `LOG_FORMAT=json`, `PUBLIC_URL` and `APP_URL`, and generates `ADMIN_API_KEY`, `TOKEN_ENCRYPTION_KEY` and the database password when they are empty. It never prints them.
5. Creates the database, installs the backend with CPU-only PyTorch, runs the migrations, builds the frontend and pulls Gemma.
6. Starts `decision-intelligence` (the API), `sils-worker` (syncs and extractions) and Caddy, and turns on nightly backups.

## 3. The GitHub App

Copy the App's private key to the server, readable only by `app`:

```bash
scp sils-app.pem SERVER:/tmp/
sudo install -D -o app -m 600 /tmp/sils-app.pem /home/app/.sils/sils-app.pem && rm /tmp/sils-app.pem
```

Add the App's settings to `.env` (`sudo -u app nano /opt/decision-intelligence/.env`): `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY_PATH=/home/app/.sils/sils-app.pem`, `GITHUB_WEBHOOK_SECRET`, `GITHUB_APP_CLIENT_ID` and `GITHUB_APP_CLIENT_SECRET`. Then restart:

```bash
sudo systemctl restart decision-intelligence sils-worker
```

In the App's settings, set the callback URL to `https://DOMAIN/api/v1/auth/callback` and the webhook URL to `https://DOMAIN/api/v1/webhooks/github`, and redeliver the `ping` event to check it. See [github-app.md](github-app.md).

## Running it

The API listens only on `127.0.0.1:8000`; Caddy is the only public entry point. Syncs and extractions run in `sils-worker`, a separate process, so a long extraction never slows down the website. If it crashes, systemd restarts it and interrupted jobs go back in the queue.

Each request is logged once as JSON with its `request_id` (also returned in the `X-Request-ID` header), method, path, status and duration, and every line written while handling it carries the same `request_id`. Webhook lines add `delivery_id` and `event`, and job lines add `job_id` and `job_kind`:

```bash
journalctl -u decision-intelligence -o cat | grep '"request_id": "abc123"'
journalctl -u sils-worker -f
```

`/api/v1/health/ready` shows whether the database, Ollama, embeddings and worker are working. Prometheus metrics are at `127.0.0.1:8000/metrics` (the API) and `127.0.0.1:8001/metrics` (the worker). The Caddyfile refuses `/metrics` from outside; keep that line if you change it. See [api-design.md](api-design.md) for the list.

## Updating

```bash
sudo bash /opt/decision-intelligence/deploy/update.sh
```

It pulls the newest code on the installed branch, takes a backup, installs new requirements, runs migrations, rebuilds the frontend, restarts both services and refreshes the monitoring config.

## Backups

`deploy/backup.sh` saves a `pg_dump` of the database to `/var/backups/sils` (owner-only, since it holds encrypted GitHub tokens) and keeps the last 7 days. `sils-backup.timer` runs it every night at about 03:00. To take one now:

```bash
sudo systemctl start sils-backup && journalctl -u sils-backup -n 5
```

The backups are on the same disk as the database, so also copy them somewhere else now and then (for example `scp` them to your laptop). CI backs up a test database, restores it and compares every table's row count on each pull request (`deploy/check-backup.sh`).

### Restoring a backup

`deploy/restore.sh` restores into a new database and refuses to overwrite one that exists. To replace the live database:

```bash
sudo systemctl stop decision-intelligence sils-worker
sudo -u postgres /opt/decision-intelligence/deploy/restore.sh /var/backups/sils/<file>.dump decision_intelligence_restored
sudo -u postgres psql -c "ALTER DATABASE decision_intelligence RENAME TO decision_intelligence_old" \
  -c "ALTER DATABASE decision_intelligence_restored RENAME TO decision_intelligence"
sudo -u app bash -c "cd /opt/decision-intelligence/backend && .venv/bin/alembic upgrade head"
sudo systemctl start decision-intelligence sils-worker
```

Drop `decision_intelligence_old` once the restored copy works.

### Copying an existing database

Importing and extracting a large repository takes hours, so copying a database that already has data is faster. Dump it on the machine with the data, copy it over, and restore it as above:

```bash
pg_dump -Fc decision_intelligence > demo.dump
scp demo.dump SERVER:/tmp/
```

The dump holds GitHub tokens encrypted with that machine's `TOKEN_ENCRYPTION_KEY`, which the server cannot read, so those people sign in again.

## Before sharing the URL

With `ADMIN_API_KEY` set, visitors can browse decisions and ask questions, but importing, syncing and extracting need the key (`sudo grep ADMIN_API_KEY /opt/decision-intelligence/.env`). Enter it in the admin key field on the page. Each visitor IP can ask `QUESTIONS_PER_MINUTE` questions a minute. Import and extract the repositories you want to show before sharing the URL, since extraction takes a few minutes.

With sign-in set up, visitors sign in with GitHub to import and sync, and only people who can push to a repository can extract it. See the [sign-in decision record](decisions/0001-github-sign-in.md) and the checklist in [SECURITY.md](../SECURITY.md).

To let maintainers install the GitHub App, make it public in its Advanced settings.

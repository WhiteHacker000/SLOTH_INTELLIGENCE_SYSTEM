# Monitoring

The backend serves Prometheus metrics at `127.0.0.1:8000/metrics` (listed in [api-design.md](api-design.md)). Prometheus reads them every 15 seconds and Grafana shows them on the **SilS** dashboard: queue depth, job runs and times, Gemma's time per thread, webhook results, request rates, server errors and the slowest routes.

Files in `deploy/monitoring/`:

| File | Goes to |
|---|---|
| `prometheus.yml` | `/etc/prometheus/prometheus.yml` |
| `grafana/datasources/prometheus.yml` | `/etc/grafana/provisioning/datasources/sils.yml` |
| `grafana/dashboards/provider.yml` | `/etc/grafana/provisioning/dashboards/sils.yml` |
| `grafana/dashboards/sils.json` | `/var/lib/grafana/dashboards/sils/sils.json` |

## On the server

Both stay on `127.0.0.1`, so nothing new is open to the internet.

```bash
apt install -y prometheus
cp deploy/monitoring/prometheus.yml /etc/prometheus/prometheus.yml
echo 'ARGS="--web.listen-address=127.0.0.1:9090"' > /etc/default/prometheus
systemctl restart prometheus

# Grafana from its own APT repository: https://grafana.com/docs/grafana/latest/setup-grafana/installation/debian/
cp deploy/monitoring/grafana/datasources/prometheus.yml /etc/grafana/provisioning/datasources/sils.yml
cp deploy/monitoring/grafana/dashboards/provider.yml /etc/grafana/provisioning/dashboards/sils.yml
mkdir -p /var/lib/grafana/dashboards/sils
cp deploy/monitoring/grafana/dashboards/sils.json /var/lib/grafana/dashboards/sils/
sed -i 's/^;http_addr =.*/http_addr = 127.0.0.1/' /etc/grafana/grafana.ini
systemctl enable --now grafana-server
```

Open Grafana through an SSH tunnel, then sign in with `admin` / `admin` and set a new password:

```bash
ssh -L 3000:127.0.0.1:3000 root@SERVER   # then open http://localhost:3000
```

The dashboard is read from the file, so after changing `sils.json` copy it again; Grafana picks it up within a minute.

## Trying it locally

With the backend running on port 8000:

```bash
brew install prometheus grafana
prometheus --config.file=deploy/monitoring/prometheus.yml --storage.tsdb.path=/tmp/sils-prometheus
```

For Grafana, copy the two provisioning files into a folder with `datasources/` and `dashboards/` subfolders, change the provider's `path` to the folder holding `sils.json`, and start it with `GF_PATHS_PROVISIONING=<that folder> grafana server --homepath "$(brew --prefix grafana)/share/grafana"`. The dashboard is at http://localhost:3000/d/sils-overview.

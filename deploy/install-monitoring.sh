#!/usr/bin/env bash
# Install Prometheus and Grafana with the SilS dashboard, both on 127.0.0.1
# only. Safe to run again; it also refreshes the config and dashboard.
#
#   sudo bash /opt/decision-intelligence/deploy/install-monitoring.sh
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/monitoring"
[[ $EUID -eq 0 ]] || { echo "Run as root (sudo)." >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive

echo "==> Prometheus"
# Without recommends, so no node exporter is opened on the network.
apt-get install -y -q --no-install-recommends prometheus
cp "$SRC/prometheus.yml" /etc/prometheus/prometheus.yml
echo 'ARGS="--web.listen-address=127.0.0.1:9090"' > /etc/default/prometheus
systemctl enable prometheus
systemctl restart prometheus

echo "==> Grafana"
if [[ ! -f /etc/apt/sources.list.d/grafana.list ]]; then
  install -d -m 755 /etc/apt/keyrings
  curl -fsSL https://apt.grafana.com/gpg.key | gpg --dearmor --yes -o /etc/apt/keyrings/grafana.gpg
  echo "deb [signed-by=/etc/apt/keyrings/grafana.gpg] https://apt.grafana.com stable main" \
    > /etc/apt/sources.list.d/grafana.list
  apt-get update -q
fi
apt-get install -y -q grafana
sed -i 's/^;\?http_addr =.*/http_addr = 127.0.0.1/' /etc/grafana/grafana.ini
cp "$SRC/grafana/datasources/prometheus.yml" /etc/grafana/provisioning/datasources/sils.yml
cp "$SRC/grafana/dashboards/provider.yml" /etc/grafana/provisioning/dashboards/sils.yml
install -d /var/lib/grafana/dashboards/sils
cp "$SRC/grafana/dashboards/sils.json" /var/lib/grafana/dashboards/sils/
systemctl enable grafana-server
systemctl restart grafana-server

echo "Grafana: ssh -L 3000:127.0.0.1:3000 <server>, then open http://localhost:3000"
echo "(first sign-in admin / admin, then set a new password)"

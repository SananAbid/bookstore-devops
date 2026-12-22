#!/usr/bin/env bash
# Deploy Prometheus, kube-state-metrics and Grafana (with provisioned datasource + dashboard).
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/lib.sh
M=monitoring

log "Deploying monitoring stack"
REDEPLOY=$(kubectl -n $M get deploy prometheus >/dev/null 2>&1 && echo yes || echo no)
kubectl apply -f monitoring/00-namespace.yaml
kubectl apply -f monitoring/kube-state-metrics/
kubectl apply -f monitoring/prometheus/
kubectl -n $M create configmap grafana-dashboards --from-file=monitoring/grafana/dashboards/ \
  --dry-run=client -o yaml | kubectl apply -f -
render monitoring/grafana/grafana.yaml | kubectl apply -f -
# pick up ConfigMap changes on re-deploys
[ "$REDEPLOY" = yes ] && kubectl -n $M rollout restart deploy/prometheus deploy/grafana >/dev/null

for d in kube-state-metrics prometheus grafana; do kubectl -n $M rollout status deploy/$d --timeout=300s; done
kubectl -n $M get deploy,pods,svc -o wide

log "Checking Prometheus scrape targets"
PROM_POD=$(kubectl -n $M get pod -l app=prometheus -o jsonpath='{.items[0].metadata.name}')
for _ in $(seq 1 18); do
  up=$(kubectl -n $M exec "$PROM_POD" -- wget -qO- 'http://localhost:9090/api/v1/query?query=sum(up)%20by%20(job)' 2>/dev/null || true)
  echo "$up" | grep -q kubernetes-pods && echo "$up" | grep -q kube-state-metrics && break
  sleep 10
done
kubectl -n $M exec "$PROM_POD" -- wget -qO- 'http://localhost:9090/api/v1/targets?state=active' \
  | python3 -c 'import json,sys; [print("%-20s %-5s %s" % (t["labels"]["job"], t["health"], t["scrapeUrl"])) for t in json.load(sys.stdin)["data"]["activeTargets"]]'

log "Checking Grafana datasource + dashboard provisioning"
GF_POD=$(kubectl -n $M get pod -l app=grafana -o jsonpath='{.items[0].metadata.name}')
kubectl -n $M exec "$GF_POD" -- wget -qO- http://localhost:3000/api/datasources/uid/prometheus/health || true; echo
kubectl -n $M exec "$GF_POD" -- wget -qO- 'http://localhost:3000/api/search?query=BookVerse' ; echo
IP=$(node_ip)
echo "Prometheus: http://$IP:30090   Grafana: http://$IP:30030 (admin / \$GRAFANA_ADMIN_PASSWORD)"

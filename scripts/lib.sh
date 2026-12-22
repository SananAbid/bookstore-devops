#!/usr/bin/env bash
# Shared helpers for the deployment / demo scripts.
NS=${NS:-bookstore}
REPORT_DIR=${REPORT_DIR:-reports}
mkdir -p "$REPORT_DIR"

log() { printf '\n\033[1;34m[%s] %s\033[0m\n' "$(date +%H:%M:%S)" "$*"; }

# Substitute ${DOCKERHUB_USER} / ${IMAGE_TAG} / ${GRAFANA_ADMIN_PASSWORD} placeholders.
render() {
  sed -e "s|\${DOCKERHUB_USER}|${DOCKERHUB_USER:-bookstore}|g" \
      -e "s|\${IMAGE_TAG}|${IMAGE_TAG:-latest}|g" \
      -e "s|\${GRAFANA_ADMIN_PASSWORD}|${GRAFANA_ADMIN_PASSWORD:-admin}|g" "$@"
}

node_ip() { kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}'; }

# Prints a URL for the frontend reachable from this machine.
# Prefers the NodePort (works on the Linux/EC2 host); falls back to a port-forward
# (needed on macOS where the Minikube node IP is not routable).
app_url() {
  local ip; ip=$(node_ip)
  if curl -s -m 2 -o /dev/null "http://$ip:30080/health"; then
    echo "http://$ip:30080"; return
  fi
  if ! curl -s -m 2 -o /dev/null "http://127.0.0.1:18080/health"; then
    pkill -f "port-forward svc/frontend 18080" 2>/dev/null || true
    nohup kubectl -n "$NS" port-forward svc/frontend 18080:80 >/dev/null 2>&1 &
    for _ in $(seq 1 20); do curl -s -m 1 -o /dev/null http://127.0.0.1:18080/health && break; sleep 1; done
  fi
  echo "http://127.0.0.1:18080"
}

# Availability probe that runs INSIDE the cluster (curl pod -> frontend Service),
# so it measures what users see through the Service load balancing and is not
# affected by port-forwards. One request every 0.2 s; results go to $1.
start_probe() {
  local out=$1
  PROBE_OUT=$out
  kubectl -n "$NS" delete pod availability-probe --ignore-not-found --wait=true >/dev/null 2>&1
  kubectl -n "$NS" run availability-probe --image=curlimages/curl:8.11.1 --restart=Never --labels=role=probe \
    --command -- sh -c 'while true; do c=$(curl -s -m 2 -o /dev/null -w "%{http_code}" http://frontend/ || true); echo "$(date +%s) ${c:-000}"; sleep 0.2; done' >/dev/null
  kubectl -n "$NS" wait --for=condition=ready pod/availability-probe --timeout=120s >/dev/null
  sleep 1
}

stop_probe() {
  local out=${1:-$PROBE_OUT}
  kubectl -n "$NS" logs availability-probe > "$out" 2>/dev/null || true
  kubectl -n "$NS" delete pod availability-probe --grace-period=0 --force >/dev/null 2>&1 || true
  local total ok
  total=$(wc -l < "$out" | tr -d ' ')
  ok=$(awk '$2==200' "$out" | wc -l | tr -d ' ')
  awk -v t="$total" -v o="$ok" 'BEGIN { printf "Availability: %d/%d requests succeeded (%.2f%%)\n", o, t, (t ? 100*o/t : 0) }'
}

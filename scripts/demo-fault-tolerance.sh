#!/usr/bin/env bash
# Fault-tolerance demo:
#   1. force-delete a frontend pod    -> ReplicaSet creates a replacement pod
#   2. force-delete a catalog pod     -> replacement; Service routes to the surviving replica
#   3. kill PID 1 inside an order-service container -> kubelet restarts the container
# An availability probe runs throughout.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/lib.sh
OUT="$REPORT_DIR/fault-tolerance"; mkdir -p "$OUT"
URL=$(app_url)

snapshot() { kubectl -n "$NS" get pods -o wide --sort-by=.metadata.creationTimestamp; }

log "Pods before failure"; snapshot | tee "$OUT/pods-before.txt"
start_probe "$OUT/probe.log"
sleep 3

victim=$(kubectl -n "$NS" get pod -l app=frontend -o jsonpath='{.items[0].metadata.name}')
log "Simulating crash: force-deleting frontend pod $victim"
t0=$(date +%s)
kubectl -n "$NS" delete pod "$victim" --grace-period=0 --force 2>&1 | grep -v Warning || true
kubectl -n "$NS" wait --for=condition=available deploy/frontend --timeout=120s
kubectl -n "$NS" rollout status deploy/frontend --timeout=180s >/dev/null
echo "frontend back to full strength after $(( $(date +%s) - t0 ))s" | tee "$OUT/recovery.txt"

victim=$(kubectl -n "$NS" get pod -l app=catalog-service -o jsonpath='{.items[0].metadata.name}')
log "Simulating crash: force-deleting catalog-service pod $victim"
t0=$(date +%s)
kubectl -n "$NS" delete pod "$victim" --grace-period=0 --force 2>&1 | grep -v Warning || true
sleep 2
kubectl -n "$NS" rollout status deploy/catalog-service --timeout=180s >/dev/null
echo "catalog-service ready again after $(( $(date +%s) - t0 ))s" | tee -a "$OUT/recovery.txt"

victim=$(kubectl -n "$NS" get pod -l app=order-service -o jsonpath='{.items[0].metadata.name}')
before=$(kubectl -n "$NS" get pod "$victim" -o jsonpath='{.status.containerStatuses[0].restartCount}')
log "Simulating process crash: sending SIGINT to PID 1 (gunicorn master) in $victim (restartCount=$before)"
# the slim image has no `kill` binary, so signal via Python; SIGINT = immediate (non-graceful) shutdown
kubectl -n "$NS" exec "$victim" -- python -c "import os, signal; os.kill(1, signal.SIGINT)" || true
t0=$(date +%s)
deadline=$(( t0 + 180 ))
until [ "$(kubectl -n "$NS" get pod "$victim" -o jsonpath='{.status.containerStatuses[0].restartCount}')" -gt "$before" ] && \
      [ "$(kubectl -n "$NS" get pod "$victim" -o jsonpath='{.status.containerStatuses[0].ready}')" = true ]; do
  [ "$(date +%s)" -lt "$deadline" ] || { echo "container did not restart within 180s"; stop_probe; exit 1; }
  sleep 1
done
echo "order-service container restarted by kubelet in $(( $(date +%s) - t0 ))s (restartCount=$(kubectl -n "$NS" get pod "$victim" -o jsonpath='{.status.containerStatuses[0].restartCount}'))" | tee -a "$OUT/recovery.txt"

sleep 3
log "Pods after recovery"; snapshot | tee "$OUT/pods-after.txt"
log "Recent events"; kubectl -n "$NS" get events --sort-by=.lastTimestamp | tail -25 | tee "$OUT/events.txt"
log "Availability during the failures"
stop_probe "$OUT/probe.log" | tee -a "$OUT/recovery.txt"
echo "Failed probe requests (timestamp code):"; awk '$2!=200' "$OUT/probe.log" | head -20
log "Post-recovery functional check"
URL=$(app_url)
for path in /health /status /; do echo "GET $path -> $(curl -s -o /dev/null -w '%{http_code}' "$URL$path")"; done

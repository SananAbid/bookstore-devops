#!/usr/bin/env bash
# HPA demo: gradually increase load on catalog-service (CPU-heavy recommendations
# endpoint) with an in-cluster load-generator Deployment, and record CPU
# utilisation + replica count every 10 s to reports/hpa/hpa-timeline.csv.
#
#   STEP_SECONDS   observation time per load level   (default 75)
#   LEVELS         load-generator replicas per step   (default "1 3 6")
#   COOLDOWN       seconds to observe scale-down      (default 180, 0 to skip)
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/lib.sh
OUT="$REPORT_DIR/hpa"; mkdir -p "$OUT"
STEP_SECONDS=${STEP_SECONDS:-75}; LEVELS=${LEVELS:-"1 3 6"}; COOLDOWN=${COOLDOWN:-180}
CSV="$OUT/hpa-timeline.csv"
echo "time,elapsed_s,phase,load_generators,cpu_utilisation_pct,current_replicas,desired_replicas" > "$CSV"
START=$(date +%s)

log "Waiting for metrics-server to report pod CPU"
for _ in $(seq 1 30); do kubectl -n "$NS" top pods >/dev/null 2>&1 && break; sleep 5; done
kubectl -n "$NS" get hpa catalog-service-hpa

sample() {  # $1 = phase, $2 = load generators
  local cpu cur des
  cpu=$(kubectl -n "$NS" get hpa catalog-service-hpa -o jsonpath='{.status.currentMetrics[0].resource.current.averageUtilization}' 2>/dev/null)
  cur=$(kubectl -n "$NS" get hpa catalog-service-hpa -o jsonpath='{.status.currentReplicas}')
  des=$(kubectl -n "$NS" get hpa catalog-service-hpa -o jsonpath='{.status.desiredReplicas}')
  printf '%s,%s,%s,%s,%s,%s,%s\n' "$(date +%H:%M:%S)" "$(( $(date +%s) - START ))" "$1" "$2" "${cpu:-0}" "$cur" "$des" | tee -a "$CSV"
}

observe() {  # $1 = phase, $2 = generators, $3 = seconds
  local end=$(( $(date +%s) + $3 ))
  while [ "$(date +%s)" -lt "$end" ]; do sample "$1" "$2"; sleep 10; done
}

cleanup() { kubectl -n "$NS" delete deploy load-generator --ignore-not-found --wait=true >/dev/null 2>&1 || true; }
trap cleanup EXIT

log "Waiting for a stable baseline (HPA at minReplicas)"
MIN=$(kubectl -n "$NS" get hpa catalog-service-hpa -o jsonpath='{.spec.minReplicas}')
for _ in $(seq 1 60); do
  [ "$(kubectl -n "$NS" get hpa catalog-service-hpa -o jsonpath='{.status.currentReplicas}')" = "$MIN" ] && break
  sleep 10
done
observe idle 0 20

kubectl apply -f load-testing/load-generator.yaml >/dev/null
for n in $LEVELS; do
  log "Load level: $n load-generator pod(s)"
  kubectl -n "$NS" scale deploy/load-generator --replicas="$n" >/dev/null
  kubectl -n "$NS" rollout status deploy/load-generator --timeout=180s >/dev/null || { echo "load generator failed to start"; exit 1; }
  observe "load-x$n" "$n" "$STEP_SECONDS"
  kubectl -n "$NS" top pods -l app=catalog-service | tee -a "$OUT/top-pods.txt" || true
done

log "Peak state"
kubectl -n "$NS" get hpa catalog-service-hpa | tee "$OUT/hpa-peak.txt"
kubectl -n "$NS" get pods -l app=catalog-service -o wide | tee -a "$OUT/hpa-peak.txt"

if [ "$COOLDOWN" -gt 0 ]; then
  log "Removing load, observing scale-down for ${COOLDOWN}s"
  cleanup
  observe cooldown 0 "$COOLDOWN"
fi
log "HPA events"
kubectl -n "$NS" describe hpa catalog-service-hpa | sed -n '/Events:/,$p' | tee "$OUT/hpa-events.txt"
log "Max replicas reached: $(cut -d, -f6 "$CSV" | tail -n +2 | sort -n | tail -1)"

#!/usr/bin/env bash
# Rolling update demo: move every microservice to NEW_TAG while a probe hits the
# frontend 5x per second, proving zero downtime (maxUnavailable=0, readiness probes).
# Usage: DOCKERHUB_USER=<user> NEW_TAG=<tag> scripts/demo-rolling-update.sh
#        (if NEW_TAG equals the running tag, a config-only rollout is performed instead)
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/lib.sh
: "${DOCKERHUB_USER:?}" "${NEW_TAG:?}"
OUT="$REPORT_DIR/rolling-update"; mkdir -p "$OUT"

CURRENT=$(kubectl -n "$NS" get deploy frontend -o jsonpath='{.spec.template.spec.containers[0].image}')
log "Rolling update: current frontend image = $CURRENT, target tag = $NEW_TAG"
URL=$(app_url)
echo "Version currently served: $(curl -s "$URL/health")"
start_probe "$OUT/probe.log"
sleep 2

repo() { case $1 in catalog-service) echo bookstore-catalog;; order-service) echo bookstore-orders;; *) echo bookstore-frontend;; esac; }
for d in catalog-service order-service frontend; do
  target="${DOCKERHUB_USER}/$(repo $d):${NEW_TAG}"
  if [ "$CURRENT" = "${DOCKERHUB_USER}/bookstore-frontend:${NEW_TAG}" ]; then
    # Same image already running (first ever build): roll out a new revision via a config change.
    target=$(kubectl -n "$NS" get deploy $d -o jsonpath='{.spec.template.spec.containers[0].image}')
    version="${NEW_TAG}-r$(date +%H%M%S)"
    cause="config update APP_VERSION=$version (rolling restart)"
  else
    version="$NEW_TAG"
    cause="rolling update to $target"
  fi
  # patch image + env in one step (one new revision), then record the change-cause
  kubectl -n "$NS" patch deploy/$d -p "{\"spec\":{\"template\":{\"spec\":{\"containers\":[{\"name\":\"$d\",\"image\":\"$target\",\"env\":[{\"name\":\"APP_VERSION\",\"value\":\"$version\"}]}]}}}}" >/dev/null
  kubectl -n "$NS" annotate deploy/$d kubernetes.io/change-cause="$cause" --overwrite >/dev/null
  log "$d: $cause"
  kubectl -n "$NS" rollout status deploy/$d --timeout=300s
  kubectl -n "$NS" get rs -l app=$d -o wide
done
sleep 3
log "Probe results during the rollout"
stop_probe "$OUT/probe.log" | tee "$OUT/summary.txt"
echo "Non-200 responses: $(awk '$2!=200' "$OUT/probe.log" | wc -l | tr -d ' ')" | tee -a "$OUT/summary.txt"
URL=$(app_url)
echo "Version now served: $(curl -s "$URL/health")" | tee -a "$OUT/summary.txt"

log "Rollout history"
for d in catalog-service order-service frontend; do kubectl -n "$NS" rollout history deploy/$d; done | tee "$OUT/history.txt"

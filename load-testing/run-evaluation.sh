#!/usr/bin/env bash
# Performance evaluation with Locust under different workload levels.
#
#   Phase 1  normal load        NORMAL_USERS users, catalog-service on 1 replica
#   Phase 2  high load, NO HPA  HIGH_USERS users, catalog-service pinned to 1 replica
#   Phase 3  high load, HPA     HIGH_USERS users, HPA (2-5 replicas) scales catalog-service up (warm-up)
#   Phase 4  high load, scaled  HIGH_USERS users, measured after scale-out has settled
#
# Replica count + CPU are sampled every 10 s while load runs. Results:
#   reports/load/<phase>_stats.csv, <phase>.html, replicas.csv, summary.md
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/lib.sh
OUT="$REPORT_DIR/load"; mkdir -p "$OUT"
NORMAL_USERS=${NORMAL_USERS:-10}; HIGH_USERS=${HIGH_USERS:-60}; PHASE_TIME=${PHASE_TIME:-120}
# Locust runs as a container on Minikube's Docker network and targets the frontend
# NodePort directly - identical on the EC2 host and on macOS (no port-forward bottleneck).
URL=${TARGET_URL:-http://$(node_ip):30080}
echo "Target: $URL"
LOCUST_IMAGE=locustio/locust:2.32.4
for i in 1 2 3 4 5; do docker image inspect "$LOCUST_IMAGE" >/dev/null 2>&1 && break; docker pull -q "$LOCUST_IMAGE" || sleep $((i * 5)); done
docker image inspect "$LOCUST_IMAGE" >/dev/null || { echo "cannot pull $LOCUST_IMAGE"; exit 1; }

run_locust() {  # $1 phase  $2 users  $3 seconds
  # Locust exits 1 when any request failed; failures are results, not script errors.
  docker run --rm --network minikube -u "$(id -u):$(id -g)" \
    -v "$PWD/load-testing:/mnt" -v "$PWD/$OUT:/out" "$LOCUST_IMAGE" \
    -f /mnt/locustfile.py --headless -u "$2" -r "$(( $2 / 10 + 1 ))" -t "${3}s" --host "$URL" \
    --csv "/out/$1" --html "/out/$1.html" --only-summary 2>&1 | tail -12 || true
}

sampler() {  # $1 phase  (runs in background)
  while true; do
    cpu=$(kubectl -n "$NS" get hpa catalog-service-hpa -o jsonpath='{.status.currentMetrics[0].resource.current.averageUtilization}' 2>/dev/null || true)
    rep=$(kubectl -n "$NS" get deploy catalog-service -o jsonpath='{.status.readyReplicas}')
    echo "$(date +%H:%M:%S),$1,${cpu:-0},${rep:-0}" >> "$OUT/replicas.csv"
    sleep 10
  done
}

phase() {  # $1 phase  $2 users  $3 seconds
  log "Phase $1: $2 users for $3 s"
  sampler "$1" & SP=$!
  run_locust "$1" "$2" "$3"
  kill $SP 2>/dev/null || true; wait $SP 2>/dev/null || true
}

hpa_patch() {  # $1 min  $2 max
  kubectl -n "$NS" patch hpa catalog-service-hpa --type merge -p "{\"spec\":{\"minReplicas\":$1,\"maxReplicas\":$2}}" >/dev/null
}

wait_replicas() {  # $1 = target ready replicas
  for _ in $(seq 1 60); do
    [ "$(kubectl -n "$NS" get deploy catalog-service -o jsonpath='{.status.readyReplicas}')" = "$1" ] && return; sleep 5
  done
}

echo "time,phase,cpu_utilisation_pct,ready_replicas" > "$OUT/replicas.csv"
trap 'kill ${SP:-} 2>/dev/null; hpa_patch 2 5' EXIT

hpa_patch 1 1; wait_replicas 1
phase 1-normal "$NORMAL_USERS" "$PHASE_TIME"
phase 2-high-no-hpa "$HIGH_USERS" "$PHASE_TIME"
hpa_patch 2 5
phase 3-high-hpa-warmup "$HIGH_USERS" "$PHASE_TIME"
phase 4-high-hpa-scaled "$HIGH_USERS" "$PHASE_TIME"

log "Summary"
python3 - "$OUT" <<'PY'
import csv, sys, pathlib
out = pathlib.Path(sys.argv[1])
reps = list(csv.DictReader(open(out / "replicas.csv")))
rows = []
for f in sorted(out.glob("*_stats.csv")):
    phase = f.name.replace("_stats.csv", "")
    agg = next(r for r in csv.DictReader(open(f)) if r["Name"] == "Aggregated")
    pr = [int(r["ready_replicas"]) for r in reps if r["phase"] == phase] or [0]
    cpu = [int(r["cpu_utilisation_pct"]) for r in reps if r["phase"] == phase] or [0]
    rows.append([phase, agg["Request Count"], agg["Failure Count"], f'{float(agg["Requests/s"]):.1f}',
                 f'{float(agg["Average Response Time"]):.0f}', agg["50%"], agg["95%"], agg["99%"],
                 f"{min(pr)}-{max(pr)}", f"{max(cpu)}"])
hdr = ["Phase", "Requests", "Failures", "Req/s", "Avg ms", "p50 ms", "p95 ms", "p99 ms", "catalog replicas", "peak CPU % of request"]
md = ["| " + " | ".join(hdr) + " |", "|" + "---|" * len(hdr)] + ["| " + " | ".join(map(str, r)) + " |" for r in rows]
(out / "summary.md").write_text("\n".join(md) + "\n")
print("\n".join(md))
PY

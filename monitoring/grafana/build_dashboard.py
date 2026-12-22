"""Generates dashboards/bookstore-dashboard.json (provisioned into Grafana)."""
import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
NS = 'namespace="bookstore"'
panels, _id = [], [0]


def nid():
    _id[0] += 1
    return _id[0]


def row(title, y):
    panels.append({"type": "row", "title": title, "id": nid(), "collapsed": False,
                   "gridPos": {"h": 1, "w": 24, "x": 0, "y": y}})


def ts(title, targets, x, y, w=12, h=8, unit="short", desc="", stack=False):
    panels.append({
        "type": "timeseries", "title": title, "description": desc, "id": nid(), "datasource": DS,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "fieldConfig": {"defaults": {"unit": unit, "custom": {
            "lineWidth": 2, "fillOpacity": 10, "showPoints": "never",
            "stacking": {"mode": "normal" if stack else "none"}}}, "overrides": []},
        "options": {"legend": {"displayMode": "table", "placement": "bottom", "calcs": ["lastNotNull", "max"]},
                    "tooltip": {"mode": "multi"}},
        "targets": [{"datasource": DS, "expr": e, "legendFormat": l, "refId": chr(65 + i)}
                    for i, (e, l) in enumerate(targets)],
    })


def stat(title, expr, x, y, w=4, h=4, unit="short", thresholds=None, legend=""):
    panels.append({
        "type": "stat", "title": title, "id": nid(), "datasource": DS,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "fieldConfig": {"defaults": {"unit": unit, "thresholds": {"mode": "absolute", "steps": thresholds or [
            {"color": "green", "value": None}]}}, "overrides": []},
        "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "area",
                    "textMode": "value_and_name"},
        "targets": [{"datasource": DS, "expr": expr, "legendFormat": legend, "refId": "A"}],
    })


# ---- Overview
row("Overview", 0)
stat("Available replicas", f'kube_deployment_status_replicas_available{{{NS}}}', 0, 1, w=8, legend="{{deployment}}")
stat("Catalog HPA replicas", f'kube_horizontalpodautoscaler_status_current_replicas{{{NS}}}', 8, 1, legend="current")
stat("Ready pods", f'sum(kube_pod_status_ready{{{NS},condition="true"}})', 12, 1, legend="ready")
stat("Restarts (1h)", f'sum(increase(kube_pod_container_status_restarts_total{{{NS}}}[1h]))', 16, 1,
     thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 1}, {"color": "red", "value": 5}],
     legend="restarts")
stat("Total req/s", 'sum(rate(http_requests_total[1m]))', 20, 1, unit="reqps", legend="req/s")

# ---- Scaling
row("Scaling & availability", 5)
ts("Running replicas per deployment",
   [(f'kube_deployment_status_replicas_available{{{NS}}}', "{{deployment}} available"),
    (f'kube_deployment_spec_replicas{{{NS}}}', "{{deployment}} desired")], 0, 6,
   desc="Number of running application replicas")
ts("HPA: catalog-service replicas vs CPU target",
   [(f'kube_horizontalpodautoscaler_status_current_replicas{{{NS}}}', "current replicas"),
    (f'kube_horizontalpodautoscaler_status_desired_replicas{{{NS}}}', "desired replicas"),
    (f'kube_horizontalpodautoscaler_spec_max_replicas{{{NS}}}', "max replicas")], 12, 6)
ts("Container restarts",
   [(f'sum by (pod) (kube_pod_container_status_restarts_total{{{NS}}})', "{{pod}}")], 0, 14,
   desc="Cumulative restarts per pod")
ts("Pod availability (ready vs not ready)",
   [(f'sum by (pod) (kube_pod_status_ready{{{NS},condition="true"}})', "{{pod}}")], 12, 14, stack=True)

# ---- Resources
row("Resource utilisation", 22)
ts("Pod CPU usage (cores)",
   [(f'sum by (pod) (rate(container_cpu_usage_seconds_total{{{NS},container!="",container!="POD"}}[1m]))',
     "{{pod}}")], 0, 23, unit="short")
ts("Pod memory working set",
   [(f'sum by (pod) (container_memory_working_set_bytes{{{NS},container!="",container!="POD"}})', "{{pod}}")],
   12, 23, unit="bytes")
ts("catalog-service CPU utilisation vs request (HPA target 50%)",
   [(f'100 * sum(rate(container_cpu_usage_seconds_total{{{NS},container="catalog-service"}}[1m])) / '
     f'sum(kube_pod_container_resource_requests{{{NS},container="catalog-service",resource="cpu"}})',
     "avg utilisation %"), ("vector(50)", "HPA target")], 0, 31, unit="percent")
ts("CPU throttling",
   [(f'sum by (pod) (rate(container_cpu_cfs_throttled_seconds_total{{{NS},container!=""}}[1m]))', "{{pod}}")],
   12, 31, unit="s")

# ---- Application performance
row("Application performance", 39)
ts("Request throughput by service",
   [('sum by (service) (rate(http_requests_total[1m]))', "{{service}}")], 0, 40, unit="reqps")
ts("Response time p95 by service",
   [('histogram_quantile(0.95, sum by (le, service) (rate(http_request_duration_seconds_bucket[1m])))',
     "{{service}} p95"),
    ('histogram_quantile(0.50, sum by (le, service) (rate(http_request_duration_seconds_bucket[1m])))',
     "{{service}} p50")], 12, 40, unit="s")
ts("Error rate (HTTP 5xx) by service",
   [('sum by (service) (rate(http_requests_total{status=~"5.."}[1m]))', "{{service}}")], 0, 48, unit="reqps")
ts("Average response time by endpoint",
   [('sum by (service, endpoint) (rate(http_request_duration_seconds_sum[1m])) / '
     'sum by (service, endpoint) (rate(http_request_duration_seconds_count[1m]))', "{{service}} {{endpoint}}")],
   12, 48, unit="s")

dashboard = {
    "uid": "bookstore-overview", "title": "BookVerse - Microservices Overview",
    "tags": ["bookstore", "kubernetes"], "timezone": "browser", "schemaVersion": 39,
    "refresh": "10s", "time": {"from": "now-30m", "to": "now"}, "editable": True, "panels": panels,
}
out = Path(__file__).with_name("dashboards") / "bookstore-dashboard.json"
out.write_text(json.dumps(dashboard, indent=2))
print(f"wrote {out} ({len(panels)} panels)")

"""Prometheus instrumentation shared by every Flask microservice.

Exposes:
  http_requests_total{service,method,endpoint,status}   request throughput / error rate
  http_request_duration_seconds{service,method,endpoint} response-time histogram
  http_requests_in_progress{service}                    concurrency gauge
"""
import time

from flask import Response, g, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

REQUESTS = Counter(
    "http_requests_total", "Total HTTP requests", ["service", "method", "endpoint", "status"]
)
LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["service", "method", "endpoint"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
IN_PROGRESS = Gauge("http_requests_in_progress", "Requests currently being served", ["service"])

SKIP = {"/metrics", "/health", "/ready"}


def register_metrics(app, service_name):
    @app.before_request
    def _start_timer():
        g._start = time.perf_counter()
        if request.path not in SKIP:
            IN_PROGRESS.labels(service_name).inc()

    @app.after_request
    def _record(response):
        if request.path in SKIP:
            return response
        # Use the route template (/api/books/<int:book_id>) to keep label cardinality low.
        endpoint = request.url_rule.rule if request.url_rule else "unmatched"
        elapsed = time.perf_counter() - getattr(g, "_start", time.perf_counter())
        REQUESTS.labels(service_name, request.method, endpoint, response.status_code).inc()
        LATENCY.labels(service_name, request.method, endpoint).observe(elapsed)
        IN_PROGRESS.labels(service_name).dec()
        return response

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)

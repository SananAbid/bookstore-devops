"""Frontend (web UI / edge service) for the BookVerse bookstore.

Renders HTML pages and orchestrates calls to the backend microservices:
  catalog-service  -> book list, add book, recommendations
  order-service    -> place order, order history
"""
import os

import requests
from flask import Flask, flash, jsonify, redirect, render_template, request, url_for

from metrics import register_metrics

SERVICE_NAME = "frontend"


class Backend:
    """HTTP gateway to the backend services (injectable for unit tests)."""

    def __init__(self, catalog_url, order_url, timeout=8):
        self.catalog_url = catalog_url.rstrip("/")
        self.order_url = order_url.rstrip("/")
        self.timeout = timeout

    def list_books(self):
        resp = requests.get(f"{self.catalog_url}/api/books", timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def get_book(self, book_id):
        resp = requests.get(f"{self.catalog_url}/api/books/{book_id}", timeout=self.timeout)
        return resp.json() if resp.ok else None

    def recommendations(self, book_id):
        resp = requests.get(f"{self.catalog_url}/api/books/{book_id}/recommendations", timeout=self.timeout)
        return resp.json().get("recommendations", []) if resp.ok else []

    def add_book(self, payload):
        resp = requests.post(f"{self.catalog_url}/api/books", json=payload, timeout=self.timeout)
        return resp.status_code, resp.json()

    def place_order(self, payload):
        resp = requests.post(f"{self.order_url}/api/orders", json=payload, timeout=self.timeout)
        return resp.status_code, resp.json()

    def list_orders(self):
        resp = requests.get(f"{self.order_url}/api/orders", timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def status(self):
        result = {}
        for name, url in (("catalog-service", self.catalog_url), ("order-service", self.order_url)):
            try:
                result[name] = requests.get(f"{url}/health", timeout=2).json()
            except (requests.RequestException, ValueError):
                result[name] = {"status": "unreachable"}
        return result


def create_app(backend=None):
    app = Flask(__name__)
    app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-me")
    app.config["APP_VERSION"] = os.environ.get("APP_VERSION", "dev")
    backend = backend or Backend(
        os.environ.get("CATALOG_URL", "http://catalog-service:5001"),
        os.environ.get("ORDER_URL", "http://order-service:5002"),
    )
    register_metrics(app, SERVICE_NAME)

    @app.context_processor
    def inject_version():
        return {"app_version": app.config["APP_VERSION"], "hostname": os.environ.get("HOSTNAME", "local")}

    @app.get("/health")
    def health():
        return jsonify(status="ok", service=SERVICE_NAME, version=app.config["APP_VERSION"])

    @app.get("/ready")
    def ready():
        return jsonify(status="ready")

    @app.get("/")
    def index():
        try:
            return render_template("index.html", books=backend.list_books(), error=None)
        except requests.RequestException:
            # friendly page, but an honest status code so probes/monitoring see the outage
            return render_template("index.html", books=[], error="Catalog service is currently unavailable."), 503

    @app.get("/books/<int:book_id>")
    def book_detail(book_id):
        book = backend.get_book(book_id)
        if book is None:
            return render_template("error.html", message="Book not found."), 404
        return render_template("book.html", book=book, recommendations=backend.recommendations(book_id))

    @app.post("/order")
    def order():
        payload = {
            "book_id": request.form.get("book_id"),
            "quantity": request.form.get("quantity", 1),
            "customer": request.form.get("customer", ""),
        }
        try:
            status, body = backend.place_order(payload)
        except requests.RequestException:
            flash("Order service is currently unavailable.", "error")
            return redirect(url_for("index"))
        if status == 201:
            return render_template("confirmation.html", order=body)
        flash(f"Order failed: {body.get('error', 'unknown error')}", "error")
        return redirect(url_for("book_detail", book_id=payload["book_id"]) if payload["book_id"] else url_for("index"))

    @app.get("/orders")
    def orders():
        try:
            return render_template("orders.html", orders=backend.list_orders(), error=None)
        except requests.RequestException:
            return render_template("orders.html", orders=[], error="Order service is currently unavailable."), 503

    @app.route("/books/new", methods=["GET", "POST"])
    def new_book():
        if request.method == "GET":
            return render_template("new_book.html")
        payload = {k: request.form.get(k, "") for k in ("title", "author", "price", "stock")}
        try:
            status, body = backend.add_book(payload)
        except requests.RequestException:
            flash("Catalog service is currently unavailable.", "error")
            return render_template("new_book.html"), 503
        if status == 201:
            flash(f"Book \u201c{body['title']}\u201d added to the catalog.", "success")
            return redirect(url_for("index"))
        for err in body.get("errors", ["could not add book"]):
            flash(err, "error")
        return render_template("new_book.html", form=payload), 400

    @app.get("/status")
    def status():
        return render_template("status.html", services=backend.status())

    return app


if __name__ == "__main__":  # pragma: no cover
    create_app().run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))

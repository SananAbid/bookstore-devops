"""Order microservice: places and stores customer orders.

Depends on catalog-service (HTTP) to look up the book price and reserve stock,
and on PostgreSQL for persistence.

Endpoints
  GET  /health            liveness probe
  GET  /ready             readiness probe (database + catalog-service reachable)
  GET  /metrics           Prometheus metrics
  GET  /api/orders        list orders (newest first, ?limit=N, default 100)
  GET  /api/orders/<id>   single order
  POST /api/orders        place an order {book_id, quantity, customer}
"""
import logging
import os
import time
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify, request
from sqlalchemy import Column, DateTime, Float, Integer, String, create_engine, select, text
from sqlalchemy.orm import declarative_base, sessionmaker

from metrics import register_metrics

SERVICE_NAME = "order-service"
Base = declarative_base()


class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True, autoincrement=True)
    customer = Column(String(120), nullable=False)
    book_id = Column(Integer, nullable=False)
    book_title = Column(String(200), nullable=False)
    quantity = Column(Integer, nullable=False)
    total_price = Column(Float, nullable=False)
    status = Column(String(20), nullable=False, default="CONFIRMED")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    def to_dict(self):
        return {
            "id": self.id,
            "customer": self.customer,
            "book_id": self.book_id,
            "book_title": self.book_title,
            "quantity": self.quantity,
            "total_price": round(self.total_price, 2),
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class CatalogClient:
    """Thin HTTP client for catalog-service (injectable for unit tests)."""

    def __init__(self, base_url, timeout=5):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def get_book(self, book_id):
        resp = requests.get(f"{self.base_url}/api/books/{book_id}", timeout=self.timeout)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()

    def reserve(self, book_id, quantity):
        resp = requests.post(
            f"{self.base_url}/api/books/{book_id}/reserve", json={"quantity": quantity}, timeout=self.timeout
        )
        return resp.status_code, resp.json()

    def healthy(self):
        try:
            return requests.get(f"{self.base_url}/health", timeout=2).ok
        except requests.RequestException:
            return False


def init_db(engine, retries=30, delay=2.0):
    for attempt in range(1, retries + 1):
        try:
            Base.metadata.create_all(engine)
            return
        except Exception as exc:  # pragma: no cover
            logging.warning("DB not ready (attempt %d/%d): %s", attempt, retries, exc)
            time.sleep(delay)
    raise RuntimeError("database unavailable")


def create_app(database_url=None, catalog_client=None):
    app = Flask(__name__)
    database_url = database_url or os.environ.get("DATABASE_URL", "sqlite:///orders.db")
    engine = create_engine(database_url, pool_pre_ping=True, future=True)
    Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    init_db(engine)
    catalog = catalog_client or CatalogClient(os.environ.get("CATALOG_URL", "http://catalog-service:5001"))
    register_metrics(app, SERVICE_NAME)

    @app.get("/health")
    def health():
        return jsonify(status="ok", service=SERVICE_NAME, version=os.environ.get("APP_VERSION", "dev"))

    @app.get("/ready")
    def ready():
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception as exc:
            return jsonify(status="not-ready", error=f"database: {exc}"), 503
        if not catalog.healthy():
            return jsonify(status="not-ready", error="catalog-service unreachable"), 503
        return jsonify(status="ready")

    @app.get("/api/orders")
    def list_orders():
        # Bounded result set: an unbounded list grows with every order and becomes
        # the slowest endpoint under sustained load.
        limit = max(1, min(request.args.get("limit", 100, type=int), 500))
        with Session() as session:
            orders = session.scalars(select(Order).order_by(Order.id.desc()).limit(limit)).all()
            return jsonify([o.to_dict() for o in orders])

    @app.get("/api/orders/<int:order_id>")
    def get_order(order_id):
        with Session() as session:
            order = session.get(Order, order_id)
            if order is None:
                return jsonify(error="order not found"), 404
            return jsonify(order.to_dict())

    @app.post("/api/orders")
    def place_order():
        data = request.get_json(silent=True) or {}
        customer = str(data.get("customer", "")).strip()
        try:
            book_id = int(data.get("book_id"))
            quantity = int(data.get("quantity", 1))
        except (TypeError, ValueError):
            return jsonify(error="book_id and quantity must be integers"), 400
        if not customer:
            return jsonify(error="customer is required"), 400
        if quantity < 1:
            return jsonify(error="quantity must be >= 1"), 400

        try:
            book = catalog.get_book(book_id)
            if book is None:
                return jsonify(error="book not found"), 404
            status, body = catalog.reserve(book_id, quantity)
        except requests.RequestException as exc:
            app.logger.error("catalog-service call failed: %s", exc)
            return jsonify(error="catalog-service unavailable"), 503

        if status == 409:
            return jsonify(error="insufficient stock", available=body.get("available")), 409
        if status != 200:
            return jsonify(error=body.get("error", "reservation failed")), 502

        with Session() as session:
            order = Order(
                customer=customer,
                book_id=book_id,
                book_title=book["title"],
                quantity=quantity,
                total_price=float(book["price"]) * quantity,
            )
            session.add(order)
            session.commit()
            return jsonify(order.to_dict()), 201

    return app


if __name__ == "__main__":  # pragma: no cover
    create_app().run(host="0.0.0.0", port=int(os.environ.get("PORT", "5002")))

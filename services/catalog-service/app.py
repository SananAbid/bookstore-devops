"""Catalog microservice: owns the book inventory (titles, prices, stock).

Endpoints
  GET  /health                         liveness probe (process is up)
  GET  /ready                          readiness probe (database reachable)
  GET  /metrics                        Prometheus metrics
  GET  /api/books                      list all books
  GET  /api/books/<id>                 single book
  POST /api/books                      create a book
  POST /api/books/<id>/reserve         atomically decrement stock (used by order-service)
  GET  /api/books/<id>/recommendations CPU-bound similarity ranking (drives HPA demo)
"""
import hashlib
import logging
import os
import time

from flask import Flask, jsonify, request
from sqlalchemy import Column, Float, Integer, String, create_engine, select, text
from sqlalchemy.orm import declarative_base, sessionmaker

from metrics import register_metrics

SERVICE_NAME = "catalog-service"
Base = declarative_base()

SEED_BOOKS = [
    ("The Pragmatic Programmer", "Andrew Hunt & David Thomas", 42.50, 25),
    ("Clean Code", "Robert C. Martin", 37.99, 30),
    ("Designing Data-Intensive Applications", "Martin Kleppmann", 49.90, 20),
    ("Kubernetes Up & Running", "Brendan Burns et al.", 44.00, 15),
    ("The Phoenix Project", "Gene Kim et al.", 24.95, 40),
    ("Site Reliability Engineering", "Betsy Beyer et al.", 39.00, 18),
]


class Book(Base):
    __tablename__ = "books"
    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String(200), nullable=False)
    author = Column(String(200), nullable=False)
    price = Column(Float, nullable=False)
    stock = Column(Integer, nullable=False, default=0)

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "author": self.author,
            "price": round(self.price, 2),
            "stock": self.stock,
        }


def init_db(engine, retries=30, delay=2.0):
    """Create tables, retrying while the database container starts up."""
    for attempt in range(1, retries + 1):
        try:
            Base.metadata.create_all(engine)
            return
        except Exception as exc:  # pragma: no cover - only hit when DB is down
            logging.warning("DB not ready (attempt %d/%d): %s", attempt, retries, exc)
            time.sleep(delay)
    raise RuntimeError("database unavailable")


def seed(session_factory):
    with session_factory() as session:
        if session.scalar(select(Book.id).limit(1)) is None:
            for title, author, price, stock in SEED_BOOKS:
                session.add(Book(title=title, author=author, price=price, stock=stock))
            session.commit()


def create_app(database_url=None, seed_data=True):
    app = Flask(__name__)
    database_url = database_url or os.environ.get("DATABASE_URL", "sqlite:///catalog.db")
    engine = create_engine(database_url, pool_pre_ping=True, future=True)
    Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    init_db(engine)
    if seed_data:
        seed(Session)

    app.config["SESSION_FACTORY"] = Session
    app.config["RECO_ITERATIONS"] = int(os.environ.get("RECO_ITERATIONS", "4000"))
    register_metrics(app, SERVICE_NAME)

    @app.get("/health")
    def health():
        return jsonify(status="ok", service=SERVICE_NAME, version=os.environ.get("APP_VERSION", "dev"))

    @app.get("/ready")
    def ready():
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return jsonify(status="ready")
        except Exception as exc:
            return jsonify(status="not-ready", error=str(exc)), 503

    @app.get("/api/books")
    def list_books():
        with Session() as session:
            books = session.scalars(select(Book).order_by(Book.id)).all()
            return jsonify([b.to_dict() for b in books])

    @app.get("/api/books/<int:book_id>")
    def get_book(book_id):
        with Session() as session:
            book = session.get(Book, book_id)
            if book is None:
                return jsonify(error="book not found"), 404
            return jsonify(book.to_dict())

    @app.post("/api/books")
    def create_book():
        data = request.get_json(silent=True) or {}
        errors = validate_book(data)
        if errors:
            return jsonify(errors=errors), 400
        with Session() as session:
            book = Book(
                title=data["title"].strip(),
                author=data["author"].strip(),
                price=float(data["price"]),
                stock=int(data.get("stock", 0)),
            )
            session.add(book)
            session.commit()
            return jsonify(book.to_dict()), 201

    @app.post("/api/books/<int:book_id>/reserve")
    def reserve(book_id):
        data = request.get_json(silent=True) or {}
        try:
            quantity = int(data.get("quantity", 1))
        except (TypeError, ValueError):
            return jsonify(error="quantity must be an integer"), 400
        if quantity < 1:
            return jsonify(error="quantity must be >= 1"), 400
        with Session() as session:
            # Row-level lock on PostgreSQL; ignored by SQLite (single writer anyway).
            book = session.execute(
                select(Book).where(Book.id == book_id).with_for_update()
            ).scalar_one_or_none()
            if book is None:
                return jsonify(error="book not found"), 404
            if book.stock < quantity:
                return jsonify(error="insufficient stock", available=book.stock), 409
            book.stock -= quantity
            session.commit()
            return jsonify(book.to_dict())

    @app.get("/api/books/<int:book_id>/recommendations")
    def recommendations(book_id):
        """Rank other books by a hash-based similarity score.

        Deliberately CPU-intensive (iterated SHA-256) so that load on this
        endpoint produces measurable CPU utilisation for the HPA.
        """
        iterations = int(request.args.get("iterations", app.config["RECO_ITERATIONS"]))
        iterations = max(1, min(iterations, 50000))
        with Session() as session:
            target = session.get(Book, book_id)
            if target is None:
                return jsonify(error="book not found"), 404
            others = session.scalars(select(Book).where(Book.id != book_id)).all()
        ranked = sorted(
            ({"book": b.to_dict(), "score": similarity(target, b, iterations)} for b in others),
            key=lambda r: r["score"],
            reverse=True,
        )
        return jsonify(book_id=book_id, recommendations=ranked[:3])

    return app


def validate_book(data):
    errors = []
    for field in ("title", "author"):
        if not str(data.get(field, "")).strip():
            errors.append(f"{field} is required")
    try:
        if float(data.get("price", -1)) < 0:
            errors.append("price must be >= 0")
    except (TypeError, ValueError):
        errors.append("price must be a number")
    try:
        if int(data.get("stock", 0)) < 0:
            errors.append("stock must be >= 0")
    except (TypeError, ValueError):
        errors.append("stock must be an integer")
    return errors


def similarity(a, b, iterations):
    digest = f"{a.title}|{a.author}|{b.title}|{b.author}".encode()
    for _ in range(iterations):
        digest = hashlib.sha256(digest).digest()
    return round(digest[0] / 255, 4)


if __name__ == "__main__":  # pragma: no cover
    create_app().run(host="0.0.0.0", port=int(os.environ.get("PORT", "5001")))

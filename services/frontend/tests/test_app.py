import pytest
import requests

from app import create_app


class FakeBackend:
    def __init__(self):
        self.books = [
            {"id": 1, "title": "Clean Code", "author": "Robert C. Martin", "price": 37.99, "stock": 3},
            {"id": 2, "title": "Refactoring", "author": "Martin Fowler", "price": 45.0, "stock": 0},
        ]
        self.orders = []
        self.down = False

    def _check(self):
        if self.down:
            raise requests.ConnectionError("down")

    def list_books(self):
        self._check()
        return self.books

    def get_book(self, book_id):
        return next((b for b in self.books if b["id"] == book_id), None)

    def recommendations(self, book_id):
        return [{"book": b, "score": 0.5} for b in self.books if b["id"] != book_id]

    def add_book(self, payload):
        if not payload["title"]:
            return 400, {"errors": ["title is required"]}
        book = {**payload, "id": len(self.books) + 1, "price": float(payload["price"]), "stock": int(payload["stock"])}
        self.books.append(book)
        return 201, book

    def place_order(self, payload):
        self._check()
        book = self.get_book(int(payload["book_id"]))
        if book["stock"] < int(payload["quantity"]):
            return 409, {"error": "insufficient stock"}
        order = {
            "id": len(self.orders) + 1,
            "customer": payload["customer"],
            "book_title": book["title"],
            "quantity": int(payload["quantity"]),
            "total_price": book["price"] * int(payload["quantity"]),
            "status": "CONFIRMED",
        }
        self.orders.append(order)
        return 201, order

    def list_orders(self):
        self._check()
        return self.orders

    def status(self):
        return {"catalog-service": {"status": "ok", "version": "t"}, "order-service": {"status": "ok"}}


@pytest.fixture
def backend():
    return FakeBackend()


@pytest.fixture
def client(backend):
    app = create_app(backend=backend)
    app.config["TESTING"] = True
    return app.test_client()


def test_health(client):
    assert client.get("/health").get_json()["service"] == "frontend"


def test_index_lists_books(client):
    html = client.get("/").get_data(as_text=True)
    assert "Clean Code" in html and "Refactoring" in html


def test_index_handles_catalog_outage(client, backend):
    backend.down = True
    resp = client.get("/")
    assert resp.status_code == 503
    assert "currently unavailable" in resp.get_data(as_text=True)


def test_orders_page_handles_order_service_outage(client, backend):
    backend.down = True
    assert client.get("/orders").status_code == 503


def test_book_detail_with_recommendations(client):
    html = client.get("/books/1").get_data(as_text=True)
    assert 'id="order-form"' in html
    assert "Refactoring" in html  # recommended


def test_book_detail_404(client):
    assert client.get("/books/99").status_code == 404


def test_place_order_renders_confirmation(client):
    resp = client.post("/order", data={"book_id": "1", "quantity": "2", "customer": "Alice"})
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Order confirmed" in html and "Alice" in html


def test_failed_order_flashes_error(client):
    resp = client.post("/order", data={"book_id": "2", "quantity": "1", "customer": "Bob"}, follow_redirects=True)
    assert "insufficient stock" in resp.get_data(as_text=True)


def test_orders_page(client):
    client.post("/order", data={"book_id": "1", "quantity": "1", "customer": "Carol"})
    assert "Carol" in client.get("/orders").get_data(as_text=True)


def test_add_book_success_and_validation(client):
    ok = client.post(
        "/books/new", data={"title": "DDD", "author": "Evans", "price": "50", "stock": "2"}, follow_redirects=True
    )
    assert "added to the catalog" in ok.get_data(as_text=True)
    bad = client.post("/books/new", data={"title": "", "author": "", "price": "", "stock": ""})
    assert bad.status_code == 400
    assert "title is required" in bad.get_data(as_text=True)


def test_status_page(client):
    assert 'id="status-catalog-service"' in client.get("/status").get_data(as_text=True)


def test_metrics(client):
    client.get("/")
    assert 'service="frontend"' in client.get("/metrics").get_data(as_text=True)

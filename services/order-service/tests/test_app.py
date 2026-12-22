import pytest
import requests

from app import create_app


class FakeCatalog:
    """In-memory stand-in for catalog-service."""

    def __init__(self):
        self.books = {1: {"id": 1, "title": "Clean Code", "price": 10.0, "stock": 5}}
        self.down = False

    def get_book(self, book_id):
        if self.down:
            raise requests.ConnectionError("catalog down")
        return self.books.get(book_id)

    def reserve(self, book_id, quantity):
        book = self.books[book_id]
        if book["stock"] < quantity:
            return 409, {"error": "insufficient stock", "available": book["stock"]}
        book["stock"] -= quantity
        return 200, book

    def healthy(self):
        return not self.down


@pytest.fixture
def catalog():
    return FakeCatalog()


@pytest.fixture
def client(tmp_path, catalog):
    app = create_app(database_url=f"sqlite:///{tmp_path}/orders.db", catalog_client=catalog)
    app.config["TESTING"] = True
    return app.test_client()


def test_health(client):
    assert client.get("/health").get_json()["service"] == "order-service"


def test_ready_depends_on_catalog(client, catalog):
    assert client.get("/ready").status_code == 200
    catalog.down = True
    assert client.get("/ready").status_code == 503


def test_place_order_success(client, catalog):
    resp = client.post("/api/orders", json={"book_id": 1, "quantity": 2, "customer": "Alice"})
    assert resp.status_code == 201
    order = resp.get_json()
    assert order["total_price"] == 20.0
    assert order["book_title"] == "Clean Code"
    assert order["status"] == "CONFIRMED"
    assert catalog.books[1]["stock"] == 3


def test_order_is_persisted_and_listed(client):
    created = client.post("/api/orders", json={"book_id": 1, "quantity": 1, "customer": "Bob"}).get_json()
    assert client.get(f"/api/orders/{created['id']}").get_json()["customer"] == "Bob"
    assert [o["id"] for o in client.get("/api/orders").get_json()] == [created["id"]]


def test_get_unknown_order(client):
    assert client.get("/api/orders/42").status_code == 404


def test_insufficient_stock(client):
    resp = client.post("/api/orders", json={"book_id": 1, "quantity": 99, "customer": "Carol"})
    assert resp.status_code == 409
    assert resp.get_json()["available"] == 5


def test_unknown_book(client):
    assert client.post("/api/orders", json={"book_id": 7, "quantity": 1, "customer": "Dan"}).status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"book_id": 1, "quantity": 1},
        {"book_id": "x", "quantity": 1, "customer": "E"},
        {"book_id": 1, "quantity": 0, "customer": "E"},
    ],
)
def test_validation_errors(client, payload):
    assert client.post("/api/orders", json=payload).status_code == 400


def test_catalog_unavailable_returns_503(client, catalog):
    catalog.down = True
    resp = client.post("/api/orders", json={"book_id": 1, "quantity": 1, "customer": "Eve"})
    assert resp.status_code == 503


def test_metrics_exposed(client):
    client.get("/api/orders")
    assert 'service="order-service"' in client.get("/metrics").get_data(as_text=True)


def test_list_orders_respects_limit(client):
    for i in range(3):
        client.post("/api/orders", json={"book_id": 1, "quantity": 1, "customer": f"c{i}"})
    orders = client.get("/api/orders?limit=2").get_json()
    assert [o["customer"] for o in orders] == ["c2", "c1"]

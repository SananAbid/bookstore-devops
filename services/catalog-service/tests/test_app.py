import pytest

from app import create_app, validate_book


@pytest.fixture
def client(tmp_path):
    app = create_app(database_url=f"sqlite:///{tmp_path}/test.db")
    app.config["TESTING"] = True
    return app.test_client()


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.get_json()["service"] == "catalog-service"


def test_ready_reports_database_ok(client):
    assert client.get("/ready").get_json()["status"] == "ready"


def test_seed_data_listed(client):
    books = client.get("/api/books").get_json()
    assert len(books) == 6
    assert {"id", "title", "author", "price", "stock"} <= books[0].keys()


def test_get_single_book_and_404(client):
    assert client.get("/api/books/1").get_json()["id"] == 1
    assert client.get("/api/books/999").status_code == 404


def test_create_book(client):
    resp = client.post(
        "/api/books", json={"title": "Test Driven Development", "author": "Kent Beck", "price": 30, "stock": 5}
    )
    assert resp.status_code == 201
    created = resp.get_json()
    assert created["title"] == "Test Driven Development"
    assert client.get(f"/api/books/{created['id']}").status_code == 200


def test_create_book_validation(client):
    resp = client.post("/api/books", json={"title": "", "price": "abc"})
    assert resp.status_code == 400
    errors = resp.get_json()["errors"]
    assert "title is required" in errors
    assert "price must be a number" in errors


def test_reserve_decrements_stock(client):
    before = client.get("/api/books/2").get_json()["stock"]
    resp = client.post("/api/books/2/reserve", json={"quantity": 3})
    assert resp.status_code == 200
    assert resp.get_json()["stock"] == before - 3


def test_reserve_insufficient_stock(client):
    stock = client.get("/api/books/1").get_json()["stock"]
    resp = client.post("/api/books/1/reserve", json={"quantity": stock + 1})
    assert resp.status_code == 409
    assert resp.get_json()["available"] == stock


@pytest.mark.parametrize("qty", [0, -2, "x"])
def test_reserve_rejects_bad_quantity(client, qty):
    assert client.post("/api/books/1/reserve", json={"quantity": qty}).status_code == 400


def test_reserve_unknown_book(client):
    assert client.post("/api/books/404/reserve", json={"quantity": 1}).status_code == 404


def test_recommendations_returns_top_three(client):
    resp = client.get("/api/books/1/recommendations?iterations=10")
    assert resp.status_code == 200
    recs = resp.get_json()["recommendations"]
    assert len(recs) == 3
    assert all(r["book"]["id"] != 1 for r in recs)
    scores = [r["score"] for r in recs]
    assert scores == sorted(scores, reverse=True)


def test_metrics_endpoint_counts_requests(client):
    client.get("/api/books")
    body = client.get("/metrics").get_data(as_text=True)
    assert "http_requests_total" in body
    assert 'service="catalog-service"' in body


def test_validate_book_accepts_valid_payload():
    assert validate_book({"title": "A", "author": "B", "price": 1.5, "stock": 2}) == []

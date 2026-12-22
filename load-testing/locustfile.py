"""Locust workload for BookVerse.

User mix (per simulated user, think time 0.5-2 s):
  weight 5  view a book page        -> frontend -> catalog-service (+ CPU-heavy recommendations)
  weight 3  browse the catalogue     -> frontend -> catalog-service
  weight 1  view order history       -> frontend -> order-service
  weight 1  place an order           -> frontend -> order-service -> catalog-service -> PostgreSQL

Run headless, e.g.:
  locust -f locustfile.py --headless -u 50 -r 5 -t 2m --host http://<minikube-ip>:30080 --csv out/high
"""
import random

from locust import HttpUser, between, task


class Shopper(HttpUser):
    wait_time = between(0.5, 2)

    @task(5)
    def view_book(self):
        self.client.get(f"/books/{random.randint(1, 6)}", name="/books/[id]")

    @task(3)
    def browse_catalog(self):
        self.client.get("/", name="/ (catalog)")

    @task(1)
    def order_history(self):
        self.client.get("/orders", name="/orders")

    @task(1)
    def place_order(self):
        with self.client.post(
            "/order",
            data={"book_id": random.randint(1, 6), "quantity": 1, "customer": f"load-{random.randint(1, 9999)}"},
            name="/order (POST)",
            catch_response=True,
        ) as resp:
            # an out-of-stock rejection is a valid business outcome, not an error
            if resp.status_code == 200:
                resp.success()

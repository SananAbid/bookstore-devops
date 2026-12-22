"""End-to-end user workflows exercised through a real browser (Selenium WebDriver).

Each test drives the frontend, which in turn calls catalog-service and
order-service, which persist to PostgreSQL - so these tests validate the
interaction of all microservices, not just the UI.
"""
import uuid

from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


def wait(driver, timeout=10):
    return WebDriverWait(driver, timeout)


def unique(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:6]}"


def test_homepage_lists_catalog(driver, base_url):
    driver.get(base_url + "/")
    assert "BookVerse" in driver.title
    rows = wait(driver).until(EC.presence_of_all_elements_located((By.CSS_SELECTOR, "tr.book-row")))
    assert len(rows) >= 6, "seeded catalogue should contain at least 6 books"
    titles = [r.find_element(By.CLASS_NAME, "book-title").text for r in rows]
    assert "Clean Code" in titles


def test_navigation_links(driver, base_url):
    driver.get(base_url + "/")
    driver.find_element(By.ID, "nav-orders").click()
    assert wait(driver).until(EC.title_contains("Orders"))
    driver.find_element(By.ID, "nav-add").click()
    assert wait(driver).until(EC.title_contains("Add book"))
    driver.find_element(By.ID, "brand").click()
    assert wait(driver).until(EC.title_contains("Catalog"))


def test_book_detail_shows_recommendations(driver, base_url):
    driver.get(base_url + "/")
    driver.find_element(By.ID, "view-1").click()
    assert wait(driver).until(EC.visibility_of_element_located((By.ID, "order-form")))
    recs = driver.find_elements(By.CSS_SELECTOR, "#recommendations li")
    assert len(recs) == 3


def test_place_order_end_to_end(driver, base_url):
    """Workflow: browse -> open book -> order -> confirmation -> stock decreased -> order in history."""
    customer = unique("alice")
    driver.get(base_url + "/books/2")
    stock_before = int(driver.find_element(By.ID, "book-stock").text)

    driver.find_element(By.ID, "customer").send_keys(customer)
    qty = driver.find_element(By.ID, "quantity")
    qty.clear()
    qty.send_keys("2")
    driver.find_element(By.ID, "place-order").click()

    confirmation = wait(driver).until(EC.visibility_of_element_located((By.ID, "order-confirmation")))
    assert "Order confirmed" in confirmation.text
    assert driver.find_element(By.ID, "order-customer").text == customer
    assert driver.find_element(By.ID, "order-quantity").text == "2"
    assert driver.find_element(By.ID, "order-status").text == "CONFIRMED"

    # catalog-service stock was reserved by order-service
    driver.get(base_url + "/books/2")
    assert int(driver.find_element(By.ID, "book-stock").text) == stock_before - 2

    # order-service persisted the order
    driver.find_element(By.ID, "nav-orders").click()
    customers = [c.text for c in driver.find_elements(By.CSS_SELECTOR, "td.order-customer")]
    assert customer in customers


def test_order_rejected_when_stock_insufficient(driver, base_url):
    driver.get(base_url + "/books/3")
    stock = int(driver.find_element(By.ID, "book-stock").text)
    driver.find_element(By.ID, "customer").send_keys(unique("bob"))
    qty = driver.find_element(By.ID, "quantity")
    qty.clear()
    qty.send_keys(str(stock + 100))
    driver.find_element(By.ID, "place-order").click()
    error = wait(driver).until(EC.visibility_of_element_located((By.CSS_SELECTOR, "[data-testid=flash-error]")))
    assert "insufficient stock" in error.text


def test_add_new_book(driver, base_url):
    title = unique("Release It")
    driver.get(base_url + "/books/new")
    driver.find_element(By.ID, "title").send_keys(title)
    driver.find_element(By.ID, "author").send_keys("Michael Nygard")
    driver.find_element(By.ID, "price").send_keys("41.50")
    driver.find_element(By.ID, "save-book").click()
    flash = wait(driver).until(EC.visibility_of_element_located((By.CSS_SELECTOR, "[data-testid=flash-success]")))
    assert title in flash.text
    titles = [t.text for t in driver.find_elements(By.CSS_SELECTOR, "td.book-title")]
    assert title in titles


def test_add_book_validation_error(driver, base_url):
    driver.get(base_url + "/books/new")
    driver.find_element(By.ID, "price").send_keys("not-a-number")
    driver.find_element(By.ID, "save-book").click()
    errors = [e.text for e in driver.find_elements(By.CSS_SELECTOR, "[data-testid=flash-error]")]
    assert "title is required" in errors
    assert "price must be a number" in errors


def test_service_status_page(driver, base_url):
    driver.get(base_url + "/status")
    assert driver.find_element(By.ID, "status-frontend").text == "ok"
    assert driver.find_element(By.ID, "status-catalog-service").text == "ok"
    assert driver.find_element(By.ID, "status-order-service").text == "ok"

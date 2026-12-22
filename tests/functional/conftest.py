"""Selenium WebDriver fixtures for the BookVerse functional test-suite.

Environment variables
  APP_URL        base URL of the frontend          (default http://localhost:8000)
  SELENIUM_URL   remote WebDriver / Selenium Grid  (default: local headless Chrome)
  SCREENSHOT_DIR where failure screenshots go      (default reports/screenshots)
"""
import base64
import os
import time
from pathlib import Path

import pytest
import requests
from selenium import webdriver

APP_URL = os.environ.get("APP_URL", "http://localhost:8000").rstrip("/")
SELENIUM_URL = os.environ.get("SELENIUM_URL")
SCREENSHOT_DIR = Path(os.environ.get("SCREENSHOT_DIR", "reports/screenshots"))


def _wait_for(url, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if requests.get(url, timeout=3).ok:
                return
        except requests.RequestException:
            pass
        time.sleep(2)
    raise RuntimeError(f"{url} not reachable after {timeout}s")


@pytest.fixture(scope="session")
def base_url():
    _wait_for(f"{APP_URL}/health")
    return APP_URL


@pytest.fixture(scope="session")
def driver():
    options = webdriver.ChromeOptions()
    for arg in ("--headless=new", "--no-sandbox", "--disable-dev-shm-usage", "--window-size=1366,900"):
        options.add_argument(arg)
    if SELENIUM_URL:
        _wait_for(f"{SELENIUM_URL.rsplit('/wd/hub', 1)[0]}/status")
        drv = webdriver.Remote(command_executor=SELENIUM_URL, options=options)
    else:
        drv = webdriver.Chrome(options=options)
    drv.implicitly_wait(5)
    yield drv
    drv.quit()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """On a failed test: save a PNG screenshot and embed it in the HTML report."""
    outcome = yield
    report = outcome.get_result()
    if report.when != "call" or not report.failed:
        return
    drv = item.funcargs.get("driver")
    if drv is None:
        return
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    path = SCREENSHOT_DIR / f"{item.name}.png"
    try:
        png = drv.get_screenshot_as_png()
    except Exception:  # browser session already gone
        return
    path.write_bytes(png)
    pytest_html = item.config.pluginmanager.getplugin("html")
    if pytest_html is not None:
        extras = getattr(report, "extras", [])
        extras.append(pytest_html.extras.image(base64.b64encode(png).decode(), "Failure screenshot"))
        extras.append(pytest_html.extras.url(drv.current_url, name="Page URL"))
        report.extras = extras

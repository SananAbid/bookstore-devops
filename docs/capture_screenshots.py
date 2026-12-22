"""Capture report screenshots of the running system with headless Chrome.

Usage: python docs/capture_screenshots.py OUT_DIR name=url[@WIDTHxHEIGHT] ...
Grafana pages may need a few seconds to render panels, so every page waits.
Optional env: BASIC_AUTH=user:pass (for Jenkins: logs in through the form first),
              JENKINS_URL=http://host:8080
"""
import os
import sys
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    opts = webdriver.ChromeOptions()
    for a in ("--headless=new", "--hide-scrollbars", "--force-device-scale-factor=1"):
        opts.add_argument(a)
    drv = webdriver.Chrome(options=opts)

    jenkins = os.environ.get("JENKINS_URL")
    auth = os.environ.get("BASIC_AUTH")
    if jenkins and auth:
        user, pw = auth.split(":", 1)
        drv.set_window_size(1400, 900)
        drv.get(jenkins.rstrip("/") + "/login")
        drv.find_element(By.NAME, "j_username").send_keys(user)
        drv.find_element(By.NAME, "j_password").send_keys(pw)
        drv.find_element(By.NAME, "Submit").click()
        time.sleep(2)

    for spec in sys.argv[2:]:
        name, url = spec.split("=", 1)
        size = "1600x1000"
        if "@" in url.rsplit("/", 1)[-1]:
            url, size = url.rsplit("@", 1)
        w, h = map(int, size.split("x"))
        drv.set_window_size(w, h)
        drv.get(url)
        time.sleep(float(os.environ.get("WAIT", "6")))
        path = out / f"{name}.png"
        drv.save_screenshot(str(path))
        print("saved", path)
    drv.quit()


if __name__ == "__main__":
    main()

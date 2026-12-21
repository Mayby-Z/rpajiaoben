# -*- coding: utf-8 -*-
from __future__ import annotations
import time, json
from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]

print("URL:", pg.url)
print("readyState:", pg.evaluate("() => document.readyState"))
time.sleep(3)
print("after 3s URL:", pg.url)
html = pg.evaluate("() => document.documentElement.outerHTML")
print("HTML len:", len(html))
print("HTML head:", html[:800])
print("body text:", repr(pg.evaluate("() => document.body ? document.body.innerText : 'NOBODY'")))

# 网络请求
try:
    reqs = pg.request if hasattr(pg, "request") else None
except Exception:
    reqs = None
pw.stop()

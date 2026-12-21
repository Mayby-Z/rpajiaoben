# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)

cap = []
pg.on("request", lambda r: cap.append(("REQ", r.method, r.url, r.post_data)))
pg.on("response", lambda r: cap.append(("RESP", r.status, r.url)))

mainf.locator("a:has-text('查看')").first.click()
for i in range(8):
    time.sleep(1)
    print(f"t={i+1} url={pg.url} frames={[(f.name, f.url) for f in pg.frames]}")

print("\n=== captured ===")
for kind, *rest in cap:
    if kind == "REQ":
        m, u, post = rest
        if ".do" in u or "jsp" in u:
            print("REQ", m, u, "| post:", post)
    else:
        s, u = rest
        if ".do" in u or "jsp" in u:
            print("RESP", s, u)
pg.screenshot(path="debug/view2.png", full_page=True, timeout=5000)
pw.stop()

# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)

reqs, resps, logs = [], [], []
pg.on("request", lambda r: reqs.append((r.method, r.url)))
pg.on("response", lambda r: resps.append((r.status, r.url)))
pg.on("console", lambda m: logs.append(m.text))
pg.on("pageerror", lambda e: logs.append("PAGEERROR: " + str(e)))

mainf.locator("input[title='化妆品检验申请']").first.click()
for i in range(10):
    time.sleep(1)
    print(f"t={i+1} url={pg.url} frames={[(f.name,f.url) for f in pg.frames]}")

print("\n=== .do/jsp requests ===")
for m, u in reqs:
    if ".do" in u or "jsp" in u:
        print(m, u)
print("\n=== .do/jsp responses ===")
for s, u in resps:
    if ".do" in u or "jsp" in u:
        print(s, u)
print("\n=== logs ===")
for l in logs[:30]:
    print(l)
pg.screenshot(path="debug/open2.png", full_page=True, timeout=5000)
pw.stop()

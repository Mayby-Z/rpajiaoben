# -*- coding: utf-8 -*-
import time, json
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)

cap = []
pg.on("request", lambda r: cap.append(("REQ", r.method, r.url, r.post_data)))
pg.on("response", lambda r: cap.append(("RESP", r.status, r.url)))

mainf.locator("#cname").fill("精华霜")
mainf.locator("#search").click()
time.sleep(3)
for kind, *rest in cap:
    if kind == "REQ":
        m, u, post = rest
        if ".do" in u:
            print("REQ", m, u[:120])
            print("  post:", post)
    else:
        s, u = rest
        if ".do" in u:
            print("RESP", s, u[:120])
pw.stop()

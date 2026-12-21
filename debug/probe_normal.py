# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)

cap = []
pg.on("request", lambda r: cap.append(("REQ", r.method, r.url, r.post_data, dict(r.headers))))
pg.on("response", lambda r: cap.append(("RESP", r.status, r.url)))

if mainf:
    mainf.locator("#cname").fill("玫瑰")
    mainf.locator("#search").click()
    time.sleep(2.5)

for kind, *rest in cap:
    if kind == "REQ":
        method, url, post, hdrs = rest
        if ".do" in url or "jsp" in url:
            print("REQ", method, url)
            print("  post:", post)
            print("  headers:", {k: v for k, v in hdrs.items() if k.lower() in ("x-requested-with","referer","content-type","x-token","token","cp_tokenkey","accept","origin")})
    else:
        status, url = rest
        if ".do" in url or "jsp" in url:
            print("RESP", status, url)
pw.stop()

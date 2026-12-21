# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)
print("mainframe:", mainf.url if mainf else None)

cap = []
pg.on("request", lambda r: cap.append(("REQ", r.method, r.url, r.post_data)))
pg.on("response", lambda r: cap.append(("RESP", r.status, r.url)))

if mainf:
    first_view = mainf.locator("a:has-text('查看')").first
    print("view btn count:", mainf.locator("a:has-text('查看')").count())
    # 不真正跳转，先看 toWorkitem 对应行的 pid
    pid = mainf.evaluate("()=>{const a=document.querySelector(\"a[onclick^='toWorkitem']\"); return a?a.getAttribute('onclick'):null;}")
    print("first view onclick:", pid)

pw.stop()

# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
print("current:", pg.url)

# 方案：reload（同一会话上下文，不换标签）
try:
    resp = pg.reload(wait_until="domcontentloaded", timeout=15000)
    print("reload status:", resp.status if resp else None)
except Exception as e:
    print("reload err:", repr(e)[:120])

for i in range(6):
    time.sleep(1)
    frames = [(f.name, f.url) for f in pg.frames]
    print(f"t={i+1} frames={frames}")

pg.screenshot(path="debug/recovered.png", full_page=True, timeout=5000)
pw.stop()

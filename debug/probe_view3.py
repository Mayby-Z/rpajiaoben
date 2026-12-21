# -*- coding: utf-8 -*-
import time, json
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)

seen = {}
def on_resp(r):
    if "task.do" in r.url or "getWorkItem" in r.url:
        try:
            seen[r.url.split("?")[0]] = {"status": r.status, "body": r.text()[:300]}
        except Exception as e:
            seen[r.url] = {"status": r.status, "err": str(e)[:80]}
pg.on("response", on_resp)

mainf.locator("a:has-text('查看')").first.click()
time.sleep(3)
print(json.dumps(seen, ensure_ascii=False, indent=2))

# 看是否有弹窗/新 frame
print("\nframes:", [(f.name, f.url) for f in pg.frames])
pw.stop()

# -*- coding: utf-8 -*-
import time, json
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)

resps = []
def on_resp(r):
    if "hzpjytopinfo.do" in r.url or "getHzpJyList" in r.url:
        try:
            resps.append({"status": r.status, "url": r.url.split("?")[0], "body": r.text()[:300]})
        except Exception as e:
            resps.append({"status": r.status, "err": str(e)[:80]})
pg.on("response", on_resp)

mainf.locator("#cname").fill("玫瑰")
mainf.locator("#search").click()
time.sleep(3)
print(json.dumps(resps, ensure_ascii=False, indent=2))
pw.stop()

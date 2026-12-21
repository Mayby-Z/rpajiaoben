# -*- coding: utf-8 -*-
import time, json
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)

# 先关掉残留弹窗
pg.evaluate("()=>{try{jQuery.colorbox.close();}catch(e){}}")
time.sleep(0.5)

cap = []
def on_resp(r):
    if ".do" in r.url:
        try:
            cap.append({"status": r.status, "url": r.url.split("?")[0], "body": r.text()[:200]})
        except Exception as e:
            cap.append({"status": r.status, "url": r.url.split("?")[0], "err": str(e)[:80]})
pg.on("response", on_resp)

mainf.locator("a:has-text('查看')").first.click()
time.sleep(3)
print(json.dumps(cap, ensure_ascii=False, indent=2))
pg.screenshot(path="debug/resp_body.png", full_page=True, timeout=5000)
pw.stop()

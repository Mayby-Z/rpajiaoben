# -*- coding: utf-8 -*-
from __future__ import annotations
import time
from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9222"
LIST = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
pg.goto(LIST, wait_until="domcontentloaded", timeout=15000)

def find_main():
    for _ in range(20):
        mf = next((f for f in pg.frames if f.name == "mainframe"), None)
        if mf is not None:
            return mf
        time.sleep(0.5)
    return None

mainf = find_main()
print("mainframe:", mainf.url if mainf else None)

requests, responses, logs = [], [], []
pg.on("request", lambda r: requests.append((r.method, r.url)))
pg.on("response", lambda r: responses.append((r.status, r.url)))
pg.on("console", lambda m: logs.append(m.text))
pg.on("pageerror", lambda e: logs.append("PAGEERROR: " + str(e)))

mainf.locator("input[title='化妆品检验申请']").first.click()
for i in range(12):
    time.sleep(1)
    print(f"t={i+1}s url={pg.url} frames={len(pg.frames)}")

print("\n=== requests (.do/jsp) ===")
for m, u in requests:
    if any(k in u for k in [".do", "jsp"]):
        print(m, u)
print("\n=== responses (.do/jsp) ===")
for s, u in responses:
    if any(k in u for k in [".do", "jsp"]):
        print(s, u)
print("\n=== console ===")
for l in logs[:30]:
    print(l)
pg.screenshot(path="debug/create_traced.png", full_page=True, timeout=5000)
pw.stop()

# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
LIST = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
print("goto...")
pg.goto(LIST, wait_until="domcontentloaded", timeout=15000)
for i in range(8):
    time.sleep(1)
    print(f"t={i+1} url={pg.url}")
    for j, f in enumerate(pg.frames):
        print("   ", j, repr(f.name), f.url)
pg.screenshot(path="debug/list_reloaded.png", full_page=True, timeout=5000)
pw.stop()

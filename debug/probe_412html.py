# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
LIST = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]

for attempt in range(4):
    r = pg.goto(LIST, wait_until="domcontentloaded", timeout=15000)
    body = r.text()
    print(f"--- attempt {attempt+1} status={r.status} len={len(body)}")
    if r.status == 412 or len(body) < 4000:
        print(body[:2600])
        break
    time.sleep(1)
pw.stop()

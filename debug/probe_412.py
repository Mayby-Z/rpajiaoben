# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
LIST = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
r = pg.goto(LIST, wait_until="domcontentloaded", timeout=15000)
print("status:", r.status)
time.sleep(0.5)
html = pg.evaluate("()=>document.documentElement.outerHTML")
print("HTML len:", len(html))
print(html[:3000])
pw.stop()

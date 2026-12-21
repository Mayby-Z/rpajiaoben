# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
LIST = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]

for attempt in range(3):
    r = pg.goto(LIST, wait_until="domcontentloaded", timeout=15000)
    body = r.text()
    print(f"--- attempt {attempt+1} status={r.status} bodylen={len(body)}")
    print("title:", pg.title())
    print("body head:", body[:200].replace("\n", " "))
    time.sleep(1)

# 直连子页对照
r2 = pg.goto("https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp", wait_until="domcontentloaded", timeout=15000)
print("\n=== direct list jsp status:", r2.status, "len:", len(r2.text()))
print("title:", pg.title())
print("head:", r2.text()[:200].replace("\n", " "))
pw.stop()

# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
LIST = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
if "menu.do" not in pg.url:
    pg.goto(LIST, wait_until="domcontentloaded", timeout=15000)

mainf = None
for i in range(20):
    mainf = next((f for f in pg.frames if f.name == "mainframe"), None)
    if mainf is not None:
        break
    time.sleep(0.5)

print("title:", pg.title())
print("mainframe:", mainf.url if mainf else None)
if mainf:
    print("cname:", mainf.locator("#cname").count())
    print("search:", mainf.locator("#search").count())
    print("new btn:", mainf.locator("input[title='化妆品检验申请']").count())
    print("total:", mainf.evaluate("()=>(document.body.innerText.match(/总共【\\s*\\d+\\s*】[^\\n]*/)||[''])[0]"))
pg.screenshot(path="debug/list_ok.png", full_page=True, timeout=5000)
pw.stop()

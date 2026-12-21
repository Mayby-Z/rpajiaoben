# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
LIST = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
r = pg.goto(LIST, wait_until="domcontentloaded", timeout=15000)
print("status:", r.status)
time.sleep(2)
print("url:", pg.url)
print("frames:", [(f.name, f.url) for f in pg.frames])
# 列表控件是否在顶层 main_frame（子页直开时没有嵌套 iframe）
try:
    print("cname count:", pg.locator("#cname").count())
    print("search count:", pg.locator("#search").count())
    print("new btn:", pg.locator("input[title='化妆品检验申请']").count())
    print("total:", pg.evaluate("()=>(document.body.innerText.match(/总共【\\s*\\d+\\s*】[^\\n]*/)||[''])[0]"))
except Exception as e:
    print("err:", repr(e)[:120])
pg.screenshot(path="debug/list_restored.png", full_page=True, timeout=5000)
pw.stop()

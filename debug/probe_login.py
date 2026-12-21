# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
# 尝试系统入口，看是否回登录页
for url in [
    "https://jyxt.nmpa.gov.cn:9443/jyxt/",
    "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/",
]:
    try:
        r = pg.goto(url, wait_until="domcontentloaded", timeout=12000)
        print(url, "=>", r.status if r else None, "|", pg.url)
        time.sleep(1)
        print("   body:", repr((pg.evaluate("()=>document.body?document.body.innerText:''") or "")[:120]))
    except Exception as e:
        print(url, "ERR", repr(e)[:100])
pg.screenshot(path="debug/login_check.png", full_page=True, timeout=5000)
pw.stop()

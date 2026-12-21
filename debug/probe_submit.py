# -*- coding: utf-8 -*-
import time, json
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
LIST = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]

mainf = None
for attempt in range(10):
    pg.goto(LIST, wait_until="domcontentloaded", timeout=15000)
    for i in range(20):
        mainf = next((f for f in pg.frames if f.name == "mainframe"), None)
        if mainf: break
        time.sleep(0.5)
    if mainf: break
    print(f"attempt {attempt+1} no frame")
if not mainf:
    print("FAILED"); pw.stop(); raise SystemExit

cap = []
pg.on("request", lambda r: cap.append(("REQ", r.method, r.url, r.post_data, dict(r.headers))))
pg.on("response", lambda r: cap.append(("RESP", r.status, r.url)))

mainf.locator("#search").click()
time.sleep(2)
mainf.locator("input[title='化妆品检验申请']").first.click()
time.sleep(2)

for kind, *rest in cap:
    if kind == "REQ":
        m, u, post, hdrs = rest
        if ".do" in u:
            print("\nREQ", m, u.split("?")[0])
            print("  post:", post)
            print("  headers:", json.dumps({k: v for k, v in hdrs.items()}, ensure_ascii=False))
    else:
        s, u = rest
        if ".do" in u:
            print("RESP", s, u.split("?")[0])
pw.stop()

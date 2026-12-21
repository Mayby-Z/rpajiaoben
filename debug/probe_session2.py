# -*- coding: utf-8 -*-
import time, json
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
LIST = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]

mainf = None
for attempt in range(8):
    if "menu.do" not in pg.url:
        pg.goto(LIST, wait_until="domcontentloaded", timeout=15000)
    for i in range(20):
        mainf = next((f for f in pg.frames if f.name == "mainframe"), None)
        if mainf: break
        time.sleep(0.5)
    if mainf: break
    print(f"attempt {attempt+1} no frame, reload")
    pg.reload(wait_until="domcontentloaded", timeout=15000)

if not mainf:
    print("FAILED frame"); pg.screenshot(path="debug/sess_fail.png", full_page=True); pw.stop(); raise SystemExit

# 对比 session/local
ls = pg.evaluate("()=>Object.fromEntries(Object.entries(localStorage))")
ss = pg.evaluate("()=>Object.fromEntries(Object.entries(sessionStorage))")
print("localStorage keys:", list(ls.keys()))
print("sessionStorage:", json.dumps(ss, ensure_ascii=False)[:300])
print("total:", mainf.evaluate("()=>(document.body.innerText.match(/总共【\\s*\\d+\\s*】[^\\n]*/)||[''])[0]"))

cap = []
def on_resp(r):
    if "create_process" in r.url:
        try: cap.append({"status": r.status, "body": r.text()[:150]})
        except Exception as e: cap.append({"status": r.status, "err": str(e)[:80]})
pg.on("response", on_resp)

# 点新建
mainf.locator("input[title='化妆品检验申请']").first.click()
for i in range(8):
    time.sleep(1)
    print(f"t={i+1} url={pg.url} frames={len(pg.frames)}")
print("\ncreate_process responses:", cap)
pg.screenshot(path="debug/sess_open.png", full_page=True, timeout=5000)
pw.stop()

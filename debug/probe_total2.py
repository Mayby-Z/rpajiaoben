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
    pg.goto(LIST, wait_until="domcontentloaded", timeout=15000)
    for i in range(20):
        mainf = next((f for f in pg.frames if f.name == "mainframe"), None)
        if mainf: break
        time.sleep(0.5)
    if mainf: break
    print("retry", attempt+1)

if not mainf:
    print("NO FRAME"); pw.stop(); raise SystemExit

info = mainf.evaluate(
    """() => {
      const all = Array.from(document.querySelectorAll('*'));
      const hit = all.filter(e=>/总共【\\s*\\d+\\s*】/.test(e.innerText||'') && e.children.length<=2);
      return hit.slice(0,5).map(e=>({tag:e.tagName,id:e.id,cls:e.className,text:(e.innerText||'').trim().slice(0,60),html:e.outerHTML.slice(0,180)}));
    }"""
)
print(json.dumps(info, ensure_ascii=False, indent=2))

# 表格行选择器实测
rows = mainf.evaluate(
    """() => {
      const t=document.querySelector('#itoTablelist');
      const rs=t?Array.from(t.querySelectorAll('tr')):[];
      return {count:rs.length, sample:rs.slice(0,3).map(r=>({height:r.getAttribute('height'),cls:r.className,text:(r.innerText||'').replace(/\\s+/g,' ').slice(0,60)}))};
    }"""
)
print("\nrows:", json.dumps(rows, ensure_ascii=False))
pw.stop()

# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
LIST = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]

mainf = None
for attempt in range(6):
    pg.goto(LIST, wait_until="domcontentloaded", timeout=15000)
    for i in range(16):
        mainf = next((f for f in pg.frames if f.name == "mainframe"), None)
        if mainf:
            break
        time.sleep(0.5)
    if mainf:
        print(f"mainframe ready on attempt {attempt+1}")
        break
    print(f"attempt {attempt+1}: no mainframe, retry")
    time.sleep(1)

if not mainf:
    print("FAILED to recover list frame")
    pg.screenshot(path="debug/js_fail.png", full_page=True)
    pw.stop(); raise SystemExit

js = mainf.evaluate(
    """() => {
      const out = {};
      out.createProcess = (typeof createProcess==='function') ? createProcess.toString() : 'N/A';
      out.toWorkitem = (typeof toWorkitem==='function') ? toWorkitem.toString() : 'N/A';
      out.reWorkitem = (typeof reWorkitem==='function') ? reWorkitem.toString() : 'N/A';
      out.scripts = Array.from(document.scripts).map(s=>s.src||'(inline)');
      const inline = Array.from(document.scripts).filter(s=>!s.src).map(s=>s.textContent||'').join('\\n');
      const idx = inline.indexOf('createProcess');
      out.inlineSnippet = idx>=0 ? inline.slice(Math.max(0,idx-300), idx+600) : '';
      return out;
    }"""
)
print("=== createProcess ==="); print(js["createProcess"])
print("\n=== toWorkitem ==="); print(js["toWorkitem"][:400])
print("\n=== scripts ==="); [print(s) for s in js["scripts"]]
print("\n=== inline snippet ==="); print(js["inlineSnippet"])
pw.stop()

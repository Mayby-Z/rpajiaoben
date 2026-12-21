# -*- coding: utf-8 -*-
import json
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)
info = mainf.evaluate(
    """() => {
      const t=document.querySelector('#itoTablelist');
      const all=t?Array.from(t.querySelectorAll('tr')):[];
      const byHeight=all.filter(r=>r.getAttribute('height'));
      const data=byHeight.filter(r=>/\\d{10}/.test(r.innerText||'')||r.querySelector('a[onclick]'));
      return {totalTr:all.length, heightTr:byHeight.length, dataTr:data.length,
        sample:data.slice(0,2).map(r=>({height:r.getAttribute('height'),text:(r.innerText||'').replace(/\\s+/g,' ').slice(0,70)}))};
    }"""
)
print(json.dumps(info, ensure_ascii=False, indent=2))
pw.stop()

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
      const total=document.getElementById('totalCount');
      const page=document.getElementById('__page');
      const rows=Array.from(document.querySelectorAll('#itoTablelist tr[height]')).map(r=>(r.innerText||'').replace(/\\s+/g,' ').slice(0,50));
      const cname=document.getElementById('cname');
      return {total:total?total.innerText:null, pageText:page?page.innerText.trim():null,
        cname:cname?cname.value:null, rows:rows.slice(0,5)};
    }"""
)
print(json.dumps(info, ensure_ascii=False, indent=2))
pw.stop()

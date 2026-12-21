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
      const walker=[];
      const all=Array.from(document.querySelectorAll('*'));
      const leaf=all.filter(e=>/总共【\\s*\\d+\\s*】/.test(e.innerText||''));
      // 最小元素：innerText 只含总数
      const min=leaf.filter(e=>/^\\s*总共【\\s*\\d+\\s*】[^\\n]*$/.test(e.innerText||''));
      return min.slice(0,5).map(e=>({tag:e.tagName,id:e.id,cls:(e.className||'').toString(),
        text:(e.innerText||'').trim(), html:e.outerHTML.slice(0,200),
        parentId:e.parentElement?e.parentElement.id:'', parentCls:e.parentElement?(e.parentElement.className||'').toString():''}));
    }"""
)
print(json.dumps(info, ensure_ascii=False, indent=2))
pw.stop()

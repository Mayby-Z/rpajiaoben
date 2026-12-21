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
      const all=Array.from(document.querySelectorAll('*'));
      const hit=all.filter(e=>/总共/.test(e.innerText||''));
      return hit.slice(0,8).map(e=>({tag:e.tagName,id:e.id,cls:(e.className||'').toString(),
        text:(e.innerText||'').trim().slice(0,80), nkids:e.children.length, html:e.outerHTML.slice(0,160)}));
    }"""
)
print(json.dumps(info, ensure_ascii=False, indent=2))
pw.stop()

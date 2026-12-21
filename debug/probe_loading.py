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
      const el=document.getElementById('loadMsg');
      const pag=document.getElementById('itownetPage');
      return {loadMsg: el?{id:el.id,text:el.innerText,vis:!!(el.offsetParent||el.getClientRects().length),html:el.outerHTML.slice(0,120)}:null,
        pageHTML: pag?pag.outerHTML.slice(0,400):null};
    }"""
)
print(json.dumps(info, ensure_ascii=False, indent=2))
pw.stop()

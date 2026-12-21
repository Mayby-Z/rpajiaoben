# -*- coding: utf-8 -*-
import json
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)
info = mainf.evaluate(
    """() => Array.from(document.querySelectorAll('#itownetPage span, #itownetPage div'))
      .map(e=>({tag:e.tagName,id:e.id,text:(e.innerText||'').trim()}))"""
)
print(json.dumps(info, ensure_ascii=False, indent=2))
pw.stop()

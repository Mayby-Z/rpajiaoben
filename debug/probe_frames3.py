# -*- coding: utf-8 -*-
import time, json
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
print("url:", pg.url)
for i in range(15):
    time.sleep(1)
    fr = [(f.name, f.url.split('/')[-1]) for f in pg.frames]
    print(i+1, fr)
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)
if mainf:
    info = mainf.evaluate(
        """() => {
          const all = Array.from(document.querySelectorAll('*'));
          const hit = all.filter(e=>/总共【\\s*\\d+\\s*】/.test(e.innerText||'') && e.children.length<=2);
          return hit.slice(0,5).map(e=>({tag:e.tagName,id:e.id,cls:e.className,text:(e.innerText||'').trim().slice(0,60)}));
        }"""
    )
    print("\nTOTAL:", json.dumps(info, ensure_ascii=False))
pw.stop()

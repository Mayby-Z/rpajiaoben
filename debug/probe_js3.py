# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)
if mainf is None:
    print("NO mainframe, url:", pg.url, "frames:", [(f.name, f.url) for f in pg.frames])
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
      out.inlineSnippet = idx>=0 ? inline.slice(Math.max(0,idx-300), idx+700) : '';
      out.hidden = Array.from(document.querySelectorAll('input[type=hidden]')).map(e=>({id:e.id,name:e.name,value:(e.value||'').slice(0,40)}));
      return out;
    }"""
)
print("=== createProcess ==="); print(js["createProcess"])
print("\n=== toWorkitem ==="); print(js["toWorkitem"][:500])
print("\n=== scripts ==="); [print(s) for s in js["scripts"]]
print("\n=== hidden ==="); [print(h) for h in js["hidden"]]
print("\n=== inline snippet ==="); print(js["inlineSnippet"])
pw.stop()

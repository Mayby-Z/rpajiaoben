# -*- coding: utf-8 -*-
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
info = pg.evaluate(
    """() => {
      const ov = document.getElementById('cboxOverlay');
      const box = document.getElementById('colorbox');
      const wrappers = ['#cboxLoadedContent','#cboxTitle','#cboxCurrent','#cboxPrevious','#cboxNext','#cboxClose'];
      const pick = s => { const e=document.querySelector(s); return e?{display:getComputedStyle(e).display, text:(e.innerText||'').slice(0,120), html:(e.innerHTML||'').slice(0,200)}:null; };
      return {
        overlay: ov?{display:getComputedStyle(ov).display, vis:getComputedStyle(ov).visibility}:null,
        colorbox: box?{display:getComputedStyle(box).display, html:(box.innerHTML||'').slice(0,300)}:null,
        parts: Object.fromEntries(wrappers.map(s=>[s,pick(s)])),
        iframes: Array.from(document.querySelectorAll('iframe')).map(f=>({id:f.id,src:f.src,vis:f.offsetParent!==null})),
      };
    }"""
)
import json
print(json.dumps(info, ensure_ascii=False, indent=2))
pg.screenshot(path="debug/overlay.png", full_page=True, timeout=5000)
pw.stop()

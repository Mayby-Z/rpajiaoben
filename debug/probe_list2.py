# -*- coding: utf-8 -*-
from __future__ import annotations
import json
from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9222"

pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pages = [p for c in browser.contexts for p in c.pages]
target = next((p for p in pages if "jyxt" in p.url), pages[0])

print("=== all frames ===")
for i, f in enumerate(target.frames):
    print(i, repr(f.name), f.url)

mainf = next((f for f in target.frames if f.name == "mainframe"), None)
if mainf is None:
    mainf = target.main_frame

print("\n=== tables in mainframe ===")
tables = mainf.evaluate(
    """() => Array.from(document.querySelectorAll('table')).map(t=>({
      id:t.id, cls:t.className, rows:t.querySelectorAll('tr').length,
      firstRowText:(t.querySelector('tr')||{}).innerText?((t.querySelector('tr').innerText||'').replace(/\\s+/g,' ').slice(0,80)):''
    }))"""
)
print(json.dumps(tables, ensure_ascii=False, indent=2))

print("\n=== search / new buttons ===")
btns = mainf.evaluate(
    """() => Array.from(document.querySelectorAll('input,button,a')).filter(e=>e.offsetParent!==null)
      .map(e=>({tag:e.tagName,type:e.type||'',id:e.id,name:e.name,cls:(e.className||'').toString().slice(0,30),
        title:e.title||'',value:e.value||'',text:(e.innerText||'').trim().slice(0,20),
        onclick:(e.getAttribute('onclick')||'').slice(0,90)}))"""
)
for b in btns:
    if b["title"] or b["value"] in ("查 询", "查询") or b["text"] in ("查看","复制","终止") or b["id"]:
        print(json.dumps(b, ensure_ascii=False))

print("\n=== count text ===")
cnt = mainf.evaluate("() => (document.body.innerText.match(/总共【\\s*\\d+\\s*】[^\\n]*/)||[''])[0]")
print(cnt)
pw.stop()

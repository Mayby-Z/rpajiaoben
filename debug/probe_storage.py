# -*- coding: utf-8 -*-
import json, asyncio
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]

ls = pg.evaluate("()=>Object.fromEntries(Object.entries(localStorage))")
ss = pg.evaluate("()=>Object.fromEntries(Object.entries(sessionStorage))")
print("=== localStorage ==="); print(json.dumps(ls, ensure_ascii=False, indent=2)[:1500])
print("=== sessionStorage ==="); print(json.dumps(ss, ensure_ascii=False, indent=2)[:1500])

idb = pg.evaluate(
    """async () => {
      const dbs = await indexedDB.databases();
      return dbs.map(d=>({name:d.name, version:d.version}));
    }"""
)
print("=== indexedDB ==="); print(json.dumps(idb, ensure_ascii=False))
pw.stop()

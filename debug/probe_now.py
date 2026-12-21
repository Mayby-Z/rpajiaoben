# -*- coding: utf-8 -*-
from __future__ import annotations
import json
from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pages = [p for c in browser.contexts for p in c.pages]
for i, p in enumerate(pages):
    print(f"PAGE[{i}] {p.url} | {p.title()}")
    for j, f in enumerate(p.frames):
        print(f"  FRAME[{j}] name={f.name!r} url={f.url}")
        try:
            forms = f.evaluate("() => Array.from(document.querySelectorAll('form')).map(fo=>fo.id||fo.name||'form')")
            if forms:
                print("     forms:", forms)
        except Exception as e:
            print("     err", repr(e)[:60])
pw.stop()

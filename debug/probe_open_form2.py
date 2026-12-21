# -*- coding: utf-8 -*-
"""点击新建申请后，重新枚举所有 frame / 标签页，定位申请表（不填写不提交）。"""
from __future__ import annotations
import json, time
from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9222"

pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pages = [p for c in browser.contexts for p in c.pages]
target = next((p for p in pages if "jyxt" in p.url), pages[0])
mainf = next((f for f in target.frames if f.name == "mainframe"), None)

mainf.locator("input[title='化妆品检验申请']").first.click()
time.sleep(3)

def snapshot(tag):
    print(f"\n=== {tag} ===")
    all_pages = [p for c in browser.contexts for p in c.pages]
    for i, p in enumerate(all_pages):
        print(f"PAGE[{i}] {p.url} | {p.title()}")
    for i, f in enumerate(target.frames):
        print(f"FRAME[{i}] name={f.name!r} url={f.url}")

snapshot("after click 3s")

# 在所有 frame 里找申请表 form#djForm
for f in target.frames:
    try:
        forms = f.evaluate(
            """() => Array.from(document.querySelectorAll('form')).map(fo=>({id:fo.id,name:fo.name}))"""
        )
        if forms:
            print("\nFORM in", f.name, f.url, "=>", json.dumps(forms, ensure_ascii=False))
    except Exception as exc:
        print("frame err", f.name, repr(exc)[:80])

target.screenshot(path="debug/after_open_click.png", full_page=True, timeout=5000)
print("\nscreenshot: debug/after_open_click.png")
pw.stop()

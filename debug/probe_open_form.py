# -*- coding: utf-8 -*-
"""点击新建申请，观察确认弹窗与申请表 frame/form，不填写、不提交。"""
from __future__ import annotations
import json, time
from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9222"

pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pages = [p for c in browser.contexts for p in c.pages]
target = next((p for p in pages if "jyxt" in p.url), pages[0])
mainf = next((f for f in target.frames if f.name == "mainframe"), None)

# 记录点击前的 frames
def frame_snapshot(tag):
    print(f"\n--- frames {tag} ---")
    for i, f in enumerate(target.frames):
        print(i, repr(f.name), f.url)

frame_snapshot("before click")

new_btn = mainf.locator("input[title='化妆品检验申请']")
print("new button count:", new_btn.count(), "visible:", new_btn.first.is_visible())
new_btn.first.click()

# 观察可能的确认弹窗（同一 mainframe 内的对话框）
time.sleep(1.5)
dialog_info = mainf.evaluate(
    """() => {
      const btns = Array.from(document.querySelectorAll('input[type=button],button,a'))
        .filter(e=>e.offsetParent!==null).map(e=>({
          text:(e.innerText||e.value||'').trim().slice(0,20),
          onclick:(e.getAttribute('onclick')||'').slice(0,90), title:e.title||''}));
      const bodyText = document.body.innerText;
      return {hasConfirm: /您确定要【检验申请】吗|确定要|确认/.test(bodyText),
              bodyTail: bodyText.slice(-200), btns: btns.filter(b=>b.text)};
    }"""
)
print("\n=== dialog after click ===")
print(json.dumps(dialog_info, ensure_ascii=False, indent=2))

frame_snapshot("after 1.5s")
time.sleep(2.5)
frame_snapshot("after 4s")

# 检查是否出现新的标签页
all_pages = [p for c in browser.contexts for p in c.pages]
print("\n=== pages ===")
for p in all_pages:
    print(p.url, "|", p.title())

target.screenshot(path="debug/after_open_click.png", full_page=True, timeout=5000)
print("\nscreenshot: debug/after_open_click.png")
pw.stop()

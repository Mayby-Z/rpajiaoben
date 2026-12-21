# -*- coding: utf-8 -*-
"""临时调试脚本：通过 CDP 连接已打开的申报系统，只读探测页面/frame/选择器。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9222"
TARGET_HOST = "jyxt.nmpa.gov.cn"


def main() -> None:
    pw = sync_playwright().start()
    browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
    contexts = list(browser.contexts)
    pages = []
    for ctx in contexts:
        pages.extend(list(ctx.pages))
    target = None
    for page in pages:
        try:
            if TARGET_HOST in page.url:
                target = page
                break
        except Exception:
            continue
    if target is None:
        target = pages[0] if pages else None
    if target is None:
        print("NO_PAGE")
        pw.stop()
        return

    print("=== PAGE ===")
    print("URL:", target.url)
    try:
        print("TITLE:", target.title())
    except Exception as exc:
        print("TITLE_ERR:", exc)

    print("\n=== FRAMES ===")
    for i, frame in enumerate(target.frames):
        print(f"[{i}] name={frame.name!r} url={frame.url}")

    def dump_frame(label, frame):
        print(f"\n=== DUMP {label} ===")
        try:
            data = frame.evaluate(
                """
                () => {
                  const q = s => { const el = document.querySelector(s);
                    return el ? {tag: el.tagName, id: el.id, name: el.name,
                      cls: el.className, type: el.type, value: el.value,
                      placeholder: el.placeholder, title: el.title,
                      visible: !!(el.offsetParent || el.getClientRects().length)} : null; };
                  const inputs = Array.from(document.querySelectorAll('input,select,button,a'))
                    .slice(0, 200).map(el => ({
                      tag: el.tagName, type: el.type||'', id: el.id, name: el.name,
                      cls: (el.className||'').toString().slice(0,60),
                      title: el.title||'', value: (el.value||'').slice(0,30),
                      text: (el.innerText||el.textContent||'').trim().slice(0,30),
                      onclick: (el.getAttribute('onclick')||'').slice(0,80),
                      visible: !!(el.offsetParent || el.getClientRects().length),
                    }));
                  return {
                    readyState: document.readyState,
                    bodyText: (document.body ? document.body.innerText : '').slice(0, 300),
                    inputs,
                  };
                }
                """
            )
            print("readyState:", data.get("readyState"))
            print("bodyText:", (data.get("bodyText") or "").replace("\n", " | "))
            for el in data.get("inputs", []):
                if el["visible"] or el["id"] or el["name"] or el["text"]:
                    print(json.dumps(el, ensure_ascii=False))
        except Exception as exc:
            print("DUMP_ERR:", repr(exc))

    dump_frame("top", target.main_frame)
    for i, frame in enumerate(target.frames):
        if frame is target.main_frame:
            continue
        dump_frame(f"frame#{i}", frame)

    pw.stop()


if __name__ == "__main__":
    main()

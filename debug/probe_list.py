# -*- coding: utf-8 -*-
"""只读探测：菜单链接、表格行、查询按钮绑定。"""
from __future__ import annotations

import json

from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9222"


def frame_by_url(page, part):
    for f in page.frames:
        if part in f.url:
            return f
    return None


def main() -> None:
    pw = sync_playwright().start()
    browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
    pages = [p for c in browser.contexts for p in c.pages]
    target = next((p for p in pages if "jyxt" in p.url), pages[0])

    menu = frame_by_url(target, "show_menu_tree")
    if menu:
        print("=== MENU links ===")
        links = menu.evaluate(
            """() => Array.from(document.querySelectorAll('a,input[onclick],li,span'))
              .map(el=>({tag:el.tagName,id:el.id,text:(el.innerText||'').trim().slice(0,20),
                onclick:(el.getAttribute('onclick')||'').slice(0,100),
                href:el.getAttribute&&el.getAttribute('href')}))
              .filter(x=>x.text||x.onclick)"""
        )
        for l in links:
            print(json.dumps(l, ensure_ascii=False))

    mainf = frame_by_url(target, "hzpEnterpriseApplylist")
    if mainf is None:
        mainf = next((f for f in target.frames if f.name == "mainframe"), None)
    if mainf:
        print("\n=== MAIN table rows ===")
        rows = mainf.evaluate(
            """() => {
              const table = document.querySelector('table#itoTablelist, table');
              const rows = table ? Array.from(table.querySelectorAll('tr')) : [];
              return {
                tableId: table ? table.id : '',
                rowCount: rows.length,
                rows: rows.slice(0,3).map(r=>({
                  height: r.getAttribute('height'),
                  cls: r.className,
                  text: (r.innerText||'').replace(/\\s+/g,' ').trim().slice(0,120),
                  cells: r.children.length
                })),
              };
            }"""
        )
        print(json.dumps(rows, ensure_ascii=False, indent=2))

        print("\n=== search button binding ===")
        btn = mainf.evaluate(
            """() => { const b=document.querySelector('#search'); return b?{
              id:b.id, title:b.title, onclick:b.getAttribute('onclick'),
              cls:b.className, value:b.value, type:b.type}:null;}"""
        )
        print(json.dumps(btn, ensure_ascii=False))

        print("\n=== total count element ===")
        total = mainf.evaluate(
            """() => { const el=[...document.querySelectorAll('*')].find(e=>/总共\\s*\\[?\\d+/.test(e.innerText||'')&&e.children.length===0);
              return el?{tag:el.tagName,id:el.id,text:(el.innerText||'').trim().slice(0,60)}:null;}"""
        )
        print(json.dumps(total, ensure_ascii=False))

    pw.stop()


if __name__ == "__main__":
    main()

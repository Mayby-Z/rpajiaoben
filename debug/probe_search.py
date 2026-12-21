# -*- coding: utf-8 -*-
"""只读：填写查询框 -> 点查询 -> 读结果行数/提示，不点开申请表。"""
from __future__ import annotations
import json, time
from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9222"
KEYWORD = "斑小将柔光缎采绒雾唇膏"

pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pages = [p for c in browser.contexts for p in c.pages]
target = next((p for p in pages if "jyxt" in p.url), pages[0])
mainf = next((f for f in target.frames if f.name == "mainframe"), None)

print("before cname:", repr(mainf.locator("#cname").input_value()))
mainf.locator("#cname").fill(KEYWORD)
mainf.locator("#search").click()

# 等待表格稳定
time.sleep(2.5)
state = mainf.evaluate(
    """() => {
      const rows = Array.from(document.querySelectorAll('#itoTablelist tr'));
      const dataRows = rows.filter(r=>r.querySelector('a,td[onclick]')||/\\d{10}/.test(r.innerText||''));
      const bodyText = document.body.innerText;
      const m = bodyText.match(/总共【\\s*\\d+\\s*】[^\\n]*/);
      return {
        total: m ? m[0].trim() : '',
        dataRowCount: dataRows.length,
        firstRows: dataRows.slice(0,5).map(r=>(r.innerText||'').replace(/\\s+/g,' ').trim().slice(0,120)),
        err: /请求出现异常|异常|失败/.test(bodyText),
      };
    }"""
)
print(json.dumps(state, ensure_ascii=False, indent=2))
target.screenshot(path="debug/after_search.png", full_page=True, timeout=5000)
print("screenshot: debug/after_search.png")
pw.stop()

# -*- coding: utf-8 -*-
import time, json
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)

# 顶层 createProcess 定义
top = pg.evaluate(
    """() => ({
      createProcess: (typeof createProcess==='function') ? createProcess.toString() : 'N/A',
      toWorkitem: (typeof toWorkitem==='function') ? toWorkitem.toString() : 'N/A',
      topScripts: Array.from(document.scripts).map(s=>s.src||'(inline)'),
    })"""
)
print("=== TOP createProcess ==="); print(top["createProcess"][:1500])
print("\n=== TOP toWorkitem ==="); print(top["toWorkitem"][:600])
print("\n=== TOP scripts ==="); [print(s) for s in top["topScripts"]]

# 拉取列表 js 源码中的 createProcess 上下文
if mainf:
    code = mainf.evaluate(
        """async () => {
          const src = Array.from(document.scripts).map(s=>s.src).find(x=>x&&x.includes('hzpEnterpriseApplylist'));
          if(!src) return {src:null, text:''};
          const t = await fetch(src, {signal: AbortSignal.timeout(6000)}).then(r=>r.text());
          const i = t.indexOf('createProcess');
          return {src, text: i>=0 ? t.slice(Math.max(0,i-200), i+700) : t.slice(0,400)};
        }"""
    )
    print("\n=== list js src:", code["src"])
    print(code["text"])
pw.stop()

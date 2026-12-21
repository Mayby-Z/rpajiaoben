# -*- coding: utf-8 -*-
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)

# 顶层框架 main_index.js 源码中令牌相关逻辑
top = pg.evaluate(
    """async () => {
      const src = Array.from(document.scripts).map(s=>s.src).find(x=>x&&x.includes('main_index'));
      let text='';
      if(src){ text = await fetch(src,{signal:AbortSignal.timeout(6000)}).then(r=>r.text()); }
      return {src, len:text.length,
        tokenHit: text.match(/[A-Za-z0-9_]{6,}=/g)?.slice(0,10),
        snippet: (()=>{ const i=text.search(/token|7QBH|antibot|seal|nonce|encrypt/i); return i>=0?text.slice(Math.max(0,i-200),i+400):''; })()};
    }"""
)
print("main_index src:", top["src"], "len:", top["len"])
print("tokenHit:", top["tokenHit"])
print("snippet:\n", top["snippet"])

# 列表 js 里 ajax url 如何拼令牌
if mainf:
    lj = mainf.evaluate(
        """async () => {
          const src = Array.from(document.scripts).map(s=>s.src).find(x=>x&&x.includes('hzpEnterpriseApplylist'));
          const t = await fetch(src,{signal:AbortSignal.timeout(6000)}).then(r=>r.text());
          const i = t.search(/\\.do|ajax|url\\s*:/);
          return t.slice(Math.max(0,i-100), i+500);
        }"""
    )
    print("\n=== list js ajax snippet ===\n", lj)
pw.stop()

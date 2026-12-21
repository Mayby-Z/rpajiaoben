# -*- coding: utf-8 -*-
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]

# 全局挂载的可疑变量/函数
glob = pg.evaluate(
    """() => {
      const out = {};
      for (const k of Object.getOwnPropertyNames(window)) {
        if (/token|seal|nonce|encrypt|sign|csrf|antibot|7QBH|nmpa|_js|waf|shield/i.test(k)) {
          let v = window[k];
          out[k] = (typeof v === 'function') ? 'function' : (typeof v === 'string' ? v.slice(0,60) : typeof v);
        }
      }
      return out;
    }"""
)
print("=== global suspects ===")
for k, v in glob.items():
    print(k, "=>", v)

# 所有已加载脚本 src 与内联脚本中搜令牌特征
scripts = pg.evaluate(
    """async () => {
      const all = Array.from(document.scripts).map(s=>({src:s.src||'', inline:(s.src?'':(s.textContent||''))}));
      const res = [];
      for (const s of all) {
        if (s.src) {
          try { const t = await fetch(s.src,{signal:AbortSignal.timeout(5000)}).then(r=>r.text());
            if (/location\\.search|URLSearchParams|\\?[A-Za-z0-9_]{6,}=|ajaxPrefilter|beforeSend|token/i.test(t)) {
              const m = t.match(/(ajaxPrefilter|beforeSend|token|nonce|seal)[\\s\\S]{0,120}/);
              res.push({src:s.src, hit:m?m[0].slice(0,160):''});
            }
          } catch(e){}
        } else if (/token|nonce|seal|7QBH|location\\.search/.test(s.inline)) {
          res.push({src:'(inline)', hit:s.inline.slice(0,300)});
        }
      }
      return res;
    }"""
)
print("\n=== script hits ===")
for r in scripts:
    print(r["src"], "::", r["hit"])
pw.stop()

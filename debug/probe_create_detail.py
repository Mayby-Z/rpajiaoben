# -*- coding: utf-8 -*-
"""定位 create_process 400 根因：抓按钮 onclick、请求头、令牌注入机制、JS 报错。"""
from __future__ import annotations
import json, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=print)
page = select_existing_page(ctx, site)
LIST = site.start_url

def ensure_list():
    global page, mainf
    for attempt in range(6):
        mainf = next((f for f in page.frames if f.name == "mainframe"), None)
        if mainf and "Applylist" in (mainf.url or ""):
            return mainf
        try:
            page.goto(LIST, wait_until="domcontentloaded", timeout=20000)
        except Exception as e:
            print("goto fail", repr(e)[:80])
        for _ in range(20):
            mainf = next((f for f in page.frames if f.name == "mainframe"), None)
            if mainf and "Applylist" in (mainf.url or ""):
                return mainf
            time.sleep(0.4)
        print("retry list", attempt + 1, "url=", page.url[:90])
    return mainf

mainf = ensure_list()
print("page:", page.url[:110])
print("mainframe:", mainf.url[:100] if mainf else None)
if not mainf:
    print("NO MAINFRAME"); sys.exit(2)

# 1) 按钮 HTML / onclick
btn = mainf.locator(site.selectors["new_button"]).first
info = btn.evaluate(
    """el => ({
      outer: el.outerHTML.slice(0,600),
      onclick: el.getAttribute('onclick'),
      form: el.form ? {id:el.form.id, action:el.form.action, method:el.form.method} : null
    })"""
)
print("\n=== BUTTON ===")
print(json.dumps(info, ensure_ascii=False, indent=2))

# 2) 页面里令牌/全局函数线索
globs = mainf.evaluate(
    """() => {
      const out={};
      for(const k of Object.getOwnPropertyNames(window)){
        if(/token|seal|nonce|sign|ajax|7QBH|auth|crypt/i.test(k)){
          const v=window[k]; out[k]=typeof v==='function'?'function':(typeof v==='string'?String(v).slice(0,80):typeof v);
        }
      }
      return out;
    }"""
)
print("\n=== GLOBAL SUSPECTS ===")
print(json.dumps(globs, ensure_ascii=False, indent=2)[:1500])

# 3) 脚本里令牌逻辑
snips = mainf.evaluate(
    """async () => {
      const res=[];
      const docs=[document.parentWindow?window.top:window, window];
      for(const d of docs){
        try{
          for(const s of Array.from(d.document.scripts)){
            if(!s.src) continue;
            let t='';
            try{ t=await fetch(new URL(s.src, d.location.href),{signal:AbortSignal.timeout(5000)}).then(r=>r.text()); }catch(e){continue;}
            if(/7QBH|ajaxPrefilter|beforeSend|token|seal|nonce/i.test(t)){
              const m=t.match(/(ajaxPrefilter|beforeSend|7QBH|token|seal|nonce)[\\s\\S]{0,260}/i);
              res.push({src:s.src, hit:m?m[0].slice(0,300):''});
            }
          }
        }catch(e){}
      }
      return res;
    }"""
)
print("\n=== SCRIPT TOKEN HITS ===")
for s in snips:
    print(s["src"][:110], "::", s["hit"][:280].replace("\n", " "))

# 4) 挂监听，点击，抓请求细节 + 报错
reqs = []
errs = []
page.on("console", lambda m: errs.append(("console", m.type, m.text[:200])) if m.type == "error" else None)
page.on("pageerror", lambda e: errs.append(("pageerror", "", str(e)[:200])))
page.on(
    "request",
    lambda r: reqs.append(
        {
            "method": r.method,
            "url": r.url[:260],
            "headers": {k: v for k, v in r.headers.items() if k.lower() in
                        ("x-requested-with", "referer", "content-type", "cookie", "origin", "accept")},
            "post": (r.post_data or "")[:300],
        }
    ) if ".do" in r.url else None,
)
print("\n=== CLICK new button ===")
btn.click(timeout=10000)
time.sleep(3)
for r in reqs:
    if "create_process" in r["url"] or "hzpjytopinfo" in r["url"]:
        print(json.dumps(r, ensure_ascii=False, indent=2))
print("\n=== JS ERRORS ===")
for e in errs[:15]:
    print(e)

out = ROOT / "debug" / "diag_out"
out.mkdir(parents=True, exist_ok=True)
(out / "create_detail.json").write_text(
    json.dumps({"button": info, "globals": globs, "scripts": snips, "requests": reqs, "errors": errs},
               ensure_ascii=False, indent=2), encoding="utf-8"
)
print("\nsaved create_detail.json")

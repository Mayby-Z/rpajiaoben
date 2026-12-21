# -*- coding: utf-8 -*-
"""对照实验：抓 acw_tc/NfBCS 等 WAF cookie，测试刷新页面后弹窗请求是否恢复 200。只读为主。"""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = next((p for c in b.contexts for p in c.pages if "create_process" in p.url), None)
if not pg: print("NO FORM"); sys.exit(2)
f = next((x for x in pg.frames if x.locator("#addJYJX_00000001").count() > 0), pg.main_frame)

def wafcookies():
    return {c["name"]: str(c["value"])[:25] for c in ctx.cookies()
            if c["name"] in ("acw_tc","NfBCSins2OywO","NfBCSins2OywP")}

print("BEFORE cookies:", json.dumps(wafcookies()))

# 测试1：请求一个普通静态资源（低风险），看是否也 400 —— 判断 WAF 是否全局拦截
probe = f.evaluate("""async ()=>{
  const out={};
  for(const u of [
    '/jyxt/itownet/_static/js/_form/hzp_jy_apply.js?v=1797645152667',
    '/jyxt/itownet/hzp_jy/selectjg_xm_jyjg_find.jsp?type=1'
  ]){
    try{const r=await fetch(u,{credentials:'same-origin'});const t=await r.text();
      out[u.slice(-55)]={status:r.status,len:t.length};}
    catch(e){out[u.slice(-55)]={err:String(e).slice(0,80)};}
  }
  return out;
}""")
print("PROBE:", json.dumps(probe, ensure_ascii=False))
print("AFTER cookies:", json.dumps(wafcookies()))

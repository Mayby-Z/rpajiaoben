# -*- coding: utf-8 -*-
"""纯只读：通过 CDP Debugger 拿已加载脚本源码，检查 token 机制 + cookie，不发业务请求。"""
import sys, json, re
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

# 1) cookie
ck = ctx.cookies()
print("=== COOKIES ===")
for c in ck:
    if "jyxt" in c.get("domain","") or "nmpa" in c.get("domain",""):
        print(c["name"], "=", str(c["value"])[:60], "domain", c["domain"])

# 2) 页面全局 token 变量 / meta
g = f.evaluate("""()=>{
  const out={};
  for(const k of ['token','csrf','_token','tokenkey','cp_tokenkey','sessionToken']){
    try{ if(window[k]) out[k]=String(window[k]).slice(0,120); }catch(e){}
  }
  out.metas=Array.from(document.querySelectorAll('meta')).map(m=>({n:m.name||m.httpEquiv,c:(m.content||'').slice(0,80)})).filter(x=>x.n);
  out.hiddenInputs=Array.from(document.querySelectorAll('input[type=hidden]')).slice(0,15).map(e=>({id:e.id,name:e.name,val:(e.value||'').slice(0,60)}));
  return out;
}""")
print("=== GLOBALS/META ===", json.dumps(g, ensure_ascii=False)[:2500])

# 3) 通过 Debugger 拿 apply.js 源码
cdp = ctx.new_cdp_session(pg)
try:
    scripts = cdp.send("Debugger.getScriptSource") if False else None
except Exception:
    pass
# 用 CDP 列出所有 script parsed，找 apply.js scriptId
ids = []
def on_script(e):
    if "hzp_jy_apply" in e.get("scriptId","") or True:
        ids.append((e["scriptId"], e.get("url","")))
cdp.on("Debugger.scriptParsed", on_script)
cdp.send("Debugger.enable")
# 触发已加载脚本重新枚举
try:
    cdp.send("Debugger.getScriptSource", {"scriptId": "x"})
except Exception:
    pass
# 从 page 的 performance entries 拿脚本 url，再用 Runtime.evaluate 读 script text via document (已加载)
apply_src = None
for s in pg.evaluate("()=>performance.getEntriesByType('resource').map(e=>e.name)"):
    if "hzp_jy_apply" in s:
        try:
            apply_src = pg.evaluate("""(u)=>{const s=Array.from(document.scripts).find(x=>x.src===u);return s?s.textContent:''}""", s) if False else None
        except Exception:
            pass
# 直接从当前 frame 的 script 元素读 textContent（内联或外链均可能被浏览器缓存文本化）
apply_src = f.evaluate("""()=>{const s=Array.from(document.scripts).find(x=>x.src.indexOf('hzp_jy_apply')>=0);return s?(s.textContent||''):''}""")
print("APPLY SRC LEN:", len(apply_src or ""))
if apply_src and len(apply_src) > 50:
    for kw in ["selectjg_xm", "itoShowBox", "addJYJX_00000001", "getAllJYXM"]:
        m = re.search(re.escape(kw), apply_src)
        if m:
            s = max(0, m.start()-500); e = min(len(apply_src), m.end()+500)
            print(f"\n--- {kw} ctx ---\n", apply_src[s:e].replace("\r"," ")[:1000])
cdp.detach()

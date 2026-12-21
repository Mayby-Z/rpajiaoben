# -*- coding: utf-8 -*-
"""决定性对照：当前会话下，检查查询响应 + 检验类型弹窗 iframe 是否 400。只读低风险。"""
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

# 1) 静态 JS 探针：判断 WAF 是否放行
probe = f.evaluate("""async ()=>{
  const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
  if(!s)return {no:1};
  const r=await fetch(s.src,{credentials:'same-origin',cache:'reload'});
  return {status:r.status,len:(await r.text()).length,url:s.src.slice(-60)};
}""")
print("STATIC JS PROBE:", json.dumps(probe))

# 2) 检验类型 JSP 直接 fetch
jsp = f.evaluate("""async ()=>{
  const u='/jyxt/itownet/hzp_jy/selectjg_xm_jyjg_find.jsp?type=1&dataid=&elementId=addJYJX_00000001';
  const r=await fetch(u,{credentials:'same-origin'});
  return {status:r.status,len:(await r.text()).length};
}""")
print("XM JSP PROBE:", json.dumps(jsp))

# 3) WAF cookies 现值
waf = {c['name']: str(c['value'])[:20] for c in ctx.cookies() if c['name'] in ('acw_tc','NfBCSins2OywO','NfBCSins2OywP')}
print("WAF COOKIES:", json.dumps(waf))

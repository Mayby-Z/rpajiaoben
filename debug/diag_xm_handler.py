# -*- coding: utf-8 -*-
"""读 jQuery 绑定到 .addJYJX / #checkJYJG 的 click handler 源码。"""
import sys, json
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
f = next((x for x in pg.frames if x.name == "" and "create_process" in x.url), pg.main_frame)

handlers = f.evaluate("""()=>{
  const out={};
  function dump(sel){
    const el=document.querySelector(sel);
    if(!el) return {missing:sel};
    const res={};
    try{
      const ev=window.jQuery && jQuery._data(el,'events');
      if(ev){
        for(const k in ev){
          res[k]=(ev[k]||[]).map(h=>String(h.handler).slice(0,1500));
        }
      }
    }catch(e){res.err=String(e);}
    return res;
  }
  out.addJYJX = dump('#addJYJX_00000001');
  out.checkJYJG = dump('#checkJYJG_00000001');
  out.addJYXMRow = dump('#addJYXMRow');
  return out;
}""")
print(json.dumps(handlers, ensure_ascii=False, indent=2)[:8000])

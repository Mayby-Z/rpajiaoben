# -*- coding: utf-8 -*-
"""读固定按钮 addJYJX_00000001 的 onclick + getAllJYXM 函数源码 + colorbox 调用参数。"""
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
f = next((x for x in pg.frames if x.locator("#addJYJX_00000001").count() > 0), pg.main_frame)

out = f.evaluate("""()=>{
  const r={};
  const b=document.getElementById('addJYJX_00000001');
  r.btn = b?b.outerHTML.slice(0,500):null;
  r.btn_onclick = b?String(b.onclick).slice(0,800):null;
  for(const name of ['getAllJYXM','getXM','openXm','selectXM']){
    try{ r[name] = typeof window[name]==='function' ? String(window[name]).slice(0,3000) : null; }catch(e){r[name]='err '+e;}
  }
  return r;
}""")
print(json.dumps(out, ensure_ascii=False, indent=2)[:9000])

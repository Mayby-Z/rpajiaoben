# -*- coding: utf-8 -*-
"""只读：测试 selectjg_xm_jyjg_find.jsp 不同参数组合，找出返回 200 的条件。"""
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

res = pg.evaluate("""async () => {
  const base='/jyxt/itownet/hzp_jy/selectjg_xm_jyjg_find.jsp';
  const urls=[
    base+'?type=1&dataid=&elementId=addJYJX_00000001',
    base+'?type=1&dataid=&elementId=addJYJX_00000001&_='+Date.now(),
    base+'?selectId=addJg1&dataid=&departName=&type=1',
    base+'?selectId=addJg1&dataid=1&departName=&type=1',
    base+'?type=1',
    base,
  ];
  const out=[];
  for(const u of urls){
    try{
      const r=await fetch(u,{credentials:'same-origin',headers:{'X-Requested-With':'XMLHttpRequest'}});
      const t=await r.text();
      out.push({u:u.slice(-90),status:r.status,len:t.length,head:t.slice(0,120)});
    }catch(e){out.push({u:u.slice(-90),err:String(e).slice(0,80)});}
  }
  return out;
}""")
print(json.dumps(res, ensure_ascii=False, indent=2)[:4000])

# -*- coding: utf-8 -*-
"""找出真正调用 updateXm/addJyjxxm 打开检验类型弹窗的按钮元素。"""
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

# 找所有 onclick 含 updateXm/addJyjxxm/findXm 的元素
els = f.evaluate("""()=>{
  const out=[];
  for(const e of document.querySelectorAll('*')){
    const oc=e.getAttribute&&e.getAttribute('onclick');
    if(oc && /updateXm|addJyjxxm|findXm|selectjg_xm/.test(oc)){
      out.push({tag:e.tagName,id:e.id,name:e.name,value:e.value||'',cls:e.className||'',onclick:oc.slice(0,300),
        outer:e.outerHTML.slice(0,400)});
    }
  }
  return out.slice(0,30);
}""")
print("=== TRIGGER ELEMENTS ===")
for e in els: print(json.dumps(e, ensure_ascii=False)[:600], "\n")

# addJg1 元素信息
info = f.evaluate("""()=>{
  const out={};
  for(const id of ['addJg1','addJg','type','jg_code','jg_code_00000001','addJYJX_00000001']){
    const e=document.getElementById(id);
    out[id]=e?{tag:e.tagName,outer:e.outerHTML.slice(0,400),dataid:e.getAttribute('data-id'),value:e.value||''}:null;
  }
  // addJYJX 附近的所有兄弟元素
  const a=document.getElementById('addJYJX_00000001');
  out.siblings = a && a.parentElement ? Array.from(a.parentElement.children).map(x=>x.outerHTML.slice(0,300)).slice(0,15) : null;
  return out;
}""")
print("=== KEY ELEMENTS ===")
print(json.dumps(info, ensure_ascii=False, indent=2)[:4000])

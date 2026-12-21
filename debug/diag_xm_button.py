# -*- coding: utf-8 -*-
"""读申请表中检验类型按钮的 onclick 和 openXm 相关函数，定位 dataid 来源。"""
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

# 检验类型相关元素
els = f.evaluate("""()=>{
  const out=[];
  for(const e of document.querySelectorAll('input,button,a,td,span')){
    const s=(e.outerHTML||'');
    if(/addJYJX|selectjg_xm|检验类型|检验要求/.test(s) && s.length<500){
      out.push(s.slice(0,400));
    }
  }
  return out.slice(0,25);
}""")
print("=== ELEMENTS ===")
for e in els: print(e[:380], "\n")

# 顶层 frame 中相关函数
for frame_label, fr in (("MAIN", f), ("TOP", pg)):
    funcs = fr.evaluate("""async ()=>{
      const out={};
      for(const name of Object.getOwnPropertyNames(window)){
        if(/xm|item|check|jg|test|inspect|type/i.test(name)){
          const v=window[name];
          if(typeof v==='function'){
            const s=String(v);
            if(/selectjg_xm|addJYJX|colorbox|dataid/.test(s)) out[name]=s.slice(0,1200);
          }
        }
      }
      return out;
    }""")
    print(f"=== FUNCS {frame_label} ===")
    for k, v in funcs.items():
        print(f"-- {k} --"); print(v[:1200]); print()

# 内联脚本里搜 selectjg_xm
inline = f.evaluate("""()=>{
  const out=[];
  for(const s of document.scripts){
    if(!s.src && /selectjg_xm|addJYJX|dataid/.test(s.textContent||'')) out.push(s.textContent.slice(0,1500));
  }
  return out;
}""")
print("=== INLINE SCRIPTS ===")
for s in inline: print(s[:1500], "\n---")

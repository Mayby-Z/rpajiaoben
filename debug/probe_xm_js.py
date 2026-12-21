# -*- coding: utf-8 -*-
"""只读：从列表页/站点 JS 里找 selectjg_xm_jyjg_find.jsp 弹窗的调用方式。"""
import sys, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pages = [p for c in b.contexts for p in c.pages]
pg = next((p for p in pages if p.evaluate("()=>document.body&&document.body.innerText.length>0") if True), pages[0])

# 顶层 + 所有 frame 的脚本里搜 selectjg_xm / colorbox / dataid
res = pg.evaluate("""async () => {
  const out=[];
  const frames=[window].concat(Array.from(document.querySelectorAll('iframe')).map(f=>f.contentWindow).filter(Boolean));
  const re=/selectjg_xm_jyjg_find|dataid|addJYJX|\\.colorbox\\(/;
  for(const w of frames){
    let scripts=[];
    try{ scripts=Array.from(w.document.scripts||[]); }catch(e){continue;}
    for(const s of scripts){
      let t='';
      if(s.src){ try{ t=await fetch(new URL(s.src, w.location.href),{signal:AbortSignal.timeout(5000)}).then(r=>r.text()); }catch(e){continue;} }
      else t=s.textContent||'';
      if(re.test(t)){
        let i=t.search(/selectjg_xm_jyjg_find|addJYJX|dataid/); if(i<0)i=0;
        out.push({src:s.src||'(inline)', frame:(()=>{try{return w.location.href}catch(e){return '?'}})(),
          snippet:t.slice(Math.max(0,i-200),i+700)});
        if(out.length>=15) return out;
      }
    }
  }
  return out;
}""")
print("HITS:", len(res))
for r in res:
    print("\nSRC:", r["src"][:110])
    print("FRAME:", r["frame"][:90])
    print(r["snippet"][:800])
(ROOT/"debug"/"diag_out"/"xm_js.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
print("\nsaved")

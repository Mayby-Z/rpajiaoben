# -*- coding: utf-8 -*-
"""裸CDP重新打开检验类型弹窗，dump iframe 结构与 checkbox 命中情况。"""
import sys, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.rawrunner import RawCDP
from src.config import SiteConfig

site = SiteConfig.load("E:/AA/RPA脚本/config/jyxt_preset.json")
c = RawCDP(); c.attach_site(site.expected_host)
print("URL:", c.ev("location.href")[:110])
print("FORM:", c.ev("document.querySelectorAll('form#djForm').length"))
c.clear_overlays()
info = c._point("#addJYJX_00000001")
print("TRIGGER:", json.dumps(info, ensure_ascii=False))
if info and info.get("hit"):
    c.click_xy(info["x"], info["y"])
time.sleep(4)

r = c.ev("""(function(){
  const out=[];
  for(const f of document.querySelectorAll('iframe')){
    let o={src:(f.getAttribute('src')||f.src||'').slice(0,140)};
    try{
      const d=f.contentDocument; const fr=f.getBoundingClientRect();
      o.iframeRect=[fr.x,fr.y,fr.width,fr.height];
      o.bodylen=d&&d.body?d.body.innerText.length:-1;
      const els=d?d.querySelectorAll("#manager-tree div[id^='itocheckbox']"):[];
      o.count=els.length;
      o.samples=[];
      for(const e of Array.from(els).slice(0,5)){
        const r=e.getBoundingClientRect(); const lx=r.x+r.width/2, ly=r.y+r.height/2;
        let t=null; try{t=d.elementFromPoint(lx,ly)}catch(err){}
        o.samples.push({id:e.id,itxt:e.getAttribute('itxt'),cls:e.className,
          rect:[r.x,r.y,r.width,r.height],local:[lx,ly],
          hit:t?(t.tagName+'#'+t.id):null,
          same:!!t&&(t===e||e.contains(t)||t.contains(e)),
          top:[fr.x+lx,fr.y+ly]});
      }
    }catch(e){o.err=String(e).slice(0,80);}
    out.push(o);
  }
  return out;})()""")
print("IFRAMES:", json.dumps(r, ensure_ascii=False, indent=2)[:5000])
c.close()

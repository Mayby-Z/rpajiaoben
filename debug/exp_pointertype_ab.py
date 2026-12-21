# -*- coding: utf-8 -*-
"""A/B：确认 pointerType='mouse' 是否为触发点击的关键参数。只用无害的查询按钮。"""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page

ROOT=Path(__file__).resolve().parent.parent
site=SiteConfig.load(ROOT/"config"/"jyxt_preset.json")
_,b,ctx=get_browser_session(site,ensure_cdp_browser(site),log=lambda m:print("[LOG]",m))
pg=select_existing_page(ctx,site)
def mf():
    for _ in range(20):
        f=next((x for x in pg.frames if x.name=="mainframe"),None)
        if f:
            try:
                if f.locator("#cname").count()>0:return f
            except Exception:pass
        time.sleep(0.4)
    return None
f=mf()
if not f: print("NO MF");sys.exit(2)

rect=f.evaluate("()=>{const r=document.querySelector('#search').getBoundingClientRect();return{x:r.x,y:r.y,w:r.width,h:r.height};}")
off=pg.evaluate("()=>{const r=document.getElementById('mainframe').getBoundingClientRect();return{x:r.x,y:r.y};}")
x=off["x"]+rect["x"]+rect["w"]/2; y=off["y"]+rect["y"]+rect["h"]/2

cdp=ctx.new_cdp_session(pg)
caps=[]
pg.on("response",lambda r: caps.append(r.status) if "hzpjytopinfo" in r.url else None)

def trial(name, **extra):
    before=len(caps)
    f.evaluate("""()=>{window.__ev=[];const el=document.querySelector('#search');
      el.addEventListener('click',e=>window.__ev.push(e.isTrusted),true);}""")
    def d(t,**kw):
        p={"type":t,"x":x,"y":y}; p.update(kw); cdp.send("Input.dispatchMouseEvent",p)
    d("mouseMoved")
    time.sleep(0.2)
    kw={"button":"left","buttons":1,"clickCount":1}; kw.update(extra)
    d("mousePressed",**kw)
    time.sleep(0.1)
    kw2=dict(kw); kw2["buttons"]=0
    d("mouseReleased",**kw2)
    time.sleep(2)
    ev=f.evaluate("()=>window.__ev")
    print(f"{name}: events={ev} newRequests={len(caps)-before}")

trial("A_no_pointerType")
trial("B_with_pointerType", pointerType="mouse")
trial("C_no_pointerType_again")
print("caps:",caps)

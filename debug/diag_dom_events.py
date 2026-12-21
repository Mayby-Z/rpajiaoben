# -*- coding: utf-8 -*-
"""诊断：CDP 派发点击后，DOM 到底收到哪些事件、isTrusted 如何。"""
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

# 挂监听器（记录到 window.__ev）
f.evaluate("""()=>{
  window.__ev=[];
  const el=document.querySelector('#search');
  for(const t of ['pointerdown','mousedown','pointerup','mouseup','click']){
    el.addEventListener(t,e=>window.__ev.push({t,isTrusted:e.isTrusted,button:e.button,buttons:e.buttons,detail:e.detail}),true);
  }
  document.addEventListener('click',e=>window.__ev.push({t:'DOCclick',isTrusted:e.isTrusted,target:e.target&&e.target.id}),true);
}""")

rect=f.evaluate("()=>{const r=document.querySelector('#search').getBoundingClientRect();return{x:r.x,y:r.y,w:r.width,h:r.height};}")
off=pg.evaluate("()=>{const r=document.getElementById('mainframe').getBoundingClientRect();return{x:r.x,y:r.y};}")
x=off["x"]+rect["x"]+rect["w"]/2; y=off["y"]+rect["y"]+rect["h"]/2
print("point:",(x,y))

caps=[]
pg.on("response",lambda r: caps.append((r.status,r.url.split('?')[0])) if "hzpjytopinfo" in r.url else None)

cdp=ctx.new_cdp_session(pg)
def d(t,**kw):
    p={"type":t,"x":x,"y":y}; p.update(kw); cdp.send("Input.dispatchMouseEvent",p)

print(">>> CDP dispatch with modifiers/pointerType")
d("mouseMoved")
time.sleep(0.3)
d("mousePressed",button="left",buttons=1,clickCount=1,pointerType="mouse")
time.sleep(0.1)
d("mouseReleased",button="left",buttons=0,clickCount=1,pointerType="mouse")
time.sleep(2.5)
print("EVENTS:",json.dumps(f.evaluate("()=>window.__ev"),ensure_ascii=False))
print("CAPS:",caps)

# 对照：DOM 层 element.click()
f.evaluate("()=>window.__ev=[]")
print(">>> DOM element.click()")
f.evaluate("()=>document.querySelector('#search').click()")
time.sleep(2.5)
print("EVENTS after DOM click:",json.dumps(f.evaluate("()=>window.__ev"),ensure_ascii=False))
print("CAPS after DOM click:",caps)

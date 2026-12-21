# -*- coding: utf-8 -*-
"""验证 win32 真实点击是否被 Chrome 接收：点击无害的“查询”按钮，看是否发请求。"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page
from src import realmouse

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

# 用真实鼠标点查询按钮 #search
target=f.locator("#search").first
rect=target.evaluate("e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height,txt:e.value||e.innerText};}")
off=pg.evaluate("()=>{const r=document.getElementById('mainframe').getBoundingClientRect();return {x:r.x,y:r.y};}")
vx=off["x"]+rect["x"]+rect["w"]/2; vy=off["y"]+rect["y"]+rect["h"]/2
print("search btn rect:",rect,"=> viewport",(vx,vy))

caps=[]
pg.on("response",lambda r: caps.append((r.status,r.url.split('?')[0])) if "hzpjytopinfo" in r.url else None)

sx,sy=realmouse.real_click_viewport_point(site,vx,vy)
print("clicked search at screen",(sx,sy))
time.sleep(3)
print("CAPS (query requests):",caps)

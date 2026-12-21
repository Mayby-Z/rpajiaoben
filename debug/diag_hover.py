# -*- coding: utf-8 -*-
"""诊断：真实移动鼠标到按钮上，检查 Chrome 内 :hover 是否生效。"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser, matched_browser_windows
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

target=f.locator("#search").first
rect=target.evaluate("e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height};}")
off=pg.evaluate("()=>{const r=document.getElementById('mainframe').getBoundingClientRect();return {x:r.x,y:r.y};}")
vx=off["x"]+rect["x"]+rect["w"]/2; vy=off["y"]+rect["y"]+rect["h"]/2

import win32gui, win32api
hwnd=matched_browser_windows(site)[0]["hwnd"]
realmouse.focus_browser_window(site)
time.sleep(0.4)
ox,oy=win32gui.ClientToScreen(hwnd,(0,0))
sx=int(ox+vx); sy=int(oy+vy)
print("move to screen",(sx,sy),"client origin",(ox,oy),"viewport",(vx,vy))

# hover BEFORE
print("hover before:",target.evaluate("e=>e.matches(':hover')"))
win32api.SetCursorPos((sx,sy))
time.sleep(0.8)
print("cursor:",win32api.GetCursorPos())
print("hover after:",target.evaluate("e=>e.matches(':hover')"))
# 顶层 mouse pos via CDP? 用 elementFromPoint 对照
print("frame elementFromPoint:",f.evaluate("([x,y])=>{const e=document.elementFromPoint(x,y);return e?{tag:e.tagName,txt:e.value||e.innerText}:null;}",[rect['x']+rect['w']/2,rect['y']+rect['h']/2]))

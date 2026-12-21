# -*- coding: utf-8 -*-
"""精确复现 _click_real 的坐标计算，打印每一步，验证命中并点击。"""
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
f.locator("#cname").fill("精华霜"); f.locator("#search").click(); time.sleep(2)

target=f.locator(site.selectors["new_button"]).first
target.scroll_into_view_if_needed(timeout=8000)
time.sleep(0.3)
rect=target.evaluate("e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height};}")
off=pg.evaluate("""()=>{const me=document.getElementById('mainframe');const r=me.getBoundingClientRect();return {x:r.x,y:r.y};}""")
vx=off["x"]+rect["x"]+rect["w"]/2
vy=off["y"]+rect["y"]+rect["h"]/2
print("rect:",rect,"iframe off:",off,"=> viewport:",(vx,vy))

# 顶层命中检查
top_hit=pg.evaluate("([x,y])=>{const e=document.elementFromPoint(x,y);return e?{tag:e.tagName,id:e.id}:null;}",[vx,vy])
frame_hit=f.evaluate("([x,y])=>{const e=document.elementFromPoint(x,y);return e?{tag:e.tagName,title:e.title}:null;}",[rect["x"]+rect["w"]/2,rect["y"]+rect["h"]/2])
print("top hit:",top_hit,"frame hit:",frame_hit)

# 点击
caps=[]
pg.on("response",lambda r: caps.append((r.status,r.url.split('?')[0])) if "task.do" in r.url else None)
sx,sy=realmouse.real_click_viewport_point(site,vx,vy)
print("real_click_viewport_point -> screen:",(sx,sy))
time.sleep(5)
print("CAPS:",caps,"page:",pg.url[:90])
for fr in pg.frames:
    try:
        if fr.locator("form#djForm").count()>0: print("FORM FOUND",fr.name)
    except Exception:pass

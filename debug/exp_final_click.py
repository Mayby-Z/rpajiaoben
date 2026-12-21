# -*- coding: utf-8 -*-
"""最终真实点击实验：用 getBoundingClientRect + iframe偏移 精确定位并点击。"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser, matched_browser_windows
from src.automator import get_browser_session, select_existing_page

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT/"config"/"jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)

def mf():
    for _ in range(20):
        f=next((x for x in pg.frames if x.name=="mainframe"),None)
        if f:
            try:
                if f.locator("#cname").count()>0: return f
            except Exception: pass
        time.sleep(0.4)
    return None
f=mf()
if not f: print("NO MF"); sys.exit(2)
f.locator("#cname").fill("精华霜")
f.locator("#search").click(timeout=10000)
time.sleep(2)

# iframe 在顶层的偏移
off = pg.evaluate("""()=>{const x=document.getElementById('mainframe');const r=x.getBoundingClientRect();return {x:r.x,y:r.y};}""")
# 按钮在 frame 内的渲染矩形（getBoundingClientRect）
br = f.evaluate("""()=>{const el=document.querySelector('input[title="化妆品检验申请"]');if(!el)return null;const b=el.getBoundingClientRect();return {x:b.x,y:b.y,w:b.width,h:b.height};}""")
print("iframe offset:",off,"btn rect:",br)
vx = off["x"]+br["x"]+br["w"]/2
vy = off["y"]+br["y"]+br["h"]/2
print("TOP viewport click point:",(vx,vy))
# 验证顶层命中
hit=pg.evaluate("""([x,y])=>{const el=document.elementFromPoint(x,y);if(!el)return null;
  // 顶层 elementFromPoint 不会穿透 iframe，返回 iframe；改用 frame 内坐标验证
  return {tag:el.tagName,id:el.id};}""",[vx,vy])
print("top hit:",hit)
hit_in_frame=f.evaluate("""([x,y])=>{const el=document.elementFromPoint(x,y);return el?{tag:el.tagName,title:el.title}:null;}""",[br["x"]+br["w"]/2,br["y"]+br["h"]/2])
print("frame hit:",hit_in_frame)

# 屏幕坐标：ClientToScreen(客户区原点) + 顶层视口坐标
import win32api, win32gui, win32con
from src.browser import matched_browser_windows
hwnd=matched_browser_windows(site)[0]["hwnd"]
ox,oy=win32gui.ClientToScreen(hwnd,(0,0))
sx=int(ox+vx); sy=int(oy+vy)
print("SCREEN:",(sx,sy),"client origin:",(ox,oy))

caps=[]
pg.on("response",lambda r: caps.append((r.status,r.url.split('?')[0])) if "create_process" in r.url else None)
pg.on("framenavigated",lambda fr: print("NAV:",fr.url[:90]) if "create_process" in fr.url or "Apply" in fr.url else None)

# 置前 + 真实点击
win32gui.ShowWindow(hwnd,5)
try: win32gui.SetForegroundWindow(hwnd)
except Exception as e: print("focus err",e)
time.sleep(0.5)
win32api.SetCursorPos((sx,sy))
time.sleep(0.4)
print("cursor:",win32api.GetCursorPos())
win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
time.sleep(0.1)
win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP,0,0,0,0)
print("CLICKED")
time.sleep(5)
print("CAPS:",caps)
print("page:",pg.url[:100])
for fr in pg.frames:
    try:
        if fr.locator("form#djForm").count()>0: print("FORM FOUND in",fr.name)
    except Exception: pass

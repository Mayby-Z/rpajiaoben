# -*- coding: utf-8 -*-
"""精确坐标诊断：点击并读回鼠标位置，标出点击点，核对是否命中按钮。"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser, matched_browser_windows
from src.automator import get_browser_session, select_existing_page
from src import realmouse

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT/"config"/"jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)

def mf():
    for _ in range(20):
        f = next((x for x in pg.frames if x.name=="mainframe"), None)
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

btn=f.locator(site.selectors["new_button"]).first
btn.scroll_into_view_if_needed(timeout=8000)
time.sleep(0.3)
box=btn.bounding_box()
print("BOX:",box)

import win32gui, win32api
wins=matched_browser_windows(site)
hwnd=wins[0]["hwnd"]
origin=win32gui.ClientToScreen(hwnd,(0,0))
cx=box["x"]+box["width"]/2; cy=box["y"]+box["height"]/2
sx=int(origin[0]+cx); sy=int(origin[1]+cy)
print("client origin:",origin,"center:",(cx,cy),"=> screen:",(sx,sy))

# 焦点 + 移动 + 点击
realmouse.focus_browser_window(site)
time.sleep(0.4)
print("foreground hwnd:",win32gui.GetForegroundWindow(),"target:",hwnd)
win32api.SetCursorPos((sx,sy))
time.sleep(0.5)
print("cursor after move:",win32api.GetCursorPos())

# 用 CDP 查这个屏幕点下面是什么元素（elementFromPoint，用视口坐标 cx,cy）
hit=f.evaluate("""([x,y])=>{
  const el=document.elementFromPoint(x,y);
  return el?{tag:el.tagName,title:el.title,value:el.value,outer:el.outerHTML.slice(0,200)}:null;
}""",[cx,cy])
print("elementFromPoint(viewport cx,cy):",hit)

# 顶层也查一次
hit2=pg.evaluate("""([x,y])=>{
  const el=document.elementFromPoint(x,y);
  return el?{tag:el.tagName,id:el.id,outer:el.outerHTML.slice(0,200)}:null;
}""",[cx,cy])
print("top elementFromPoint:",hit2)

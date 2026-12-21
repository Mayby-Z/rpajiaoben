# -*- coding: utf-8 -*-
"""纯坐标诊断（不点击）：核对 bounding_box / 视口原点 / 屏幕坐标。"""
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
        f = next((x for x in pg.frames if x.name == "mainframe"), None)
        if f:
            try:
                if f.locator("#cname").count()>0: return f
            except Exception: pass
        time.sleep(0.4)
    return None
f = mf()
print("mf:", f.url[:90] if f else None)
if not f: sys.exit(2)
f.locator("#cname").fill("精华霜")
f.locator("#search").click(timeout=10000)
time.sleep(2)

btn = f.locator(site.selectors["new_button"]).first
btn.scroll_into_view_if_needed(timeout=8000)
time.sleep(0.3)

# page 视图 vs frame 视图的 box
box_page = btn.bounding_box()
print("bounding_box (via locator):", box_page)

# 顶层几何
top = pg.evaluate("""() => ({sx:screenX,sy:screenY,ow:outerWidth,iw:innerWidth,oh:outerHeight,ih:innerHeight,dpr:devicePixelRatio,
  sclX:visualViewport?visualViewport.scale:1})""")
print("top:", top)

# iframe 在顶层的位置
ifr = pg.evaluate("""() => Array.from(document.querySelectorAll('iframe')).map(x=>{
  const r=x.getBoundingClientRect(); return {id:x.id,name:x.name,x:r.x,y:r.y,w:r.width,h:r.height};})""")
print("iframes:", ifr)

# 按钮相对自己 frame 文档的矩形
r_self = btn.evaluate("e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height};}")
print("rect in its own frame:", r_self)

import win32gui, win32api
wins = matched_browser_windows(site)
print("win rect:", win32gui.GetWindowRect(wins[0]["hwnd"]))
print("client origin:", win32gui.ClientToScreen(wins[0]["hwnd"],(0,0)))

# 两种算法
ox = top["sx"] + (top["ow"]-top["iw"])/2
oy = top["sy"] + (top["oh"]-top["ih"])
cx = box_page["x"]+box_page["width"]/2
cy = box_page["y"]+box_page["height"]/2
print(f"A: origin=({ox:.0f},{oy:.0f}) center=({cx:.0f},{cy:.0f}) => screen=({int(ox+cx)},{int(oy+cy)})")
print(f"B: client origin + center => ({int(win32gui.ClientToScreen(wins[0]['hwnd'],(0,0))[0]+cx)},{int(win32gui.ClientToScreen(wins[0]['hwnd'],(0,0))[1]+cy)})")

# 把鼠标移到 A 处读回
win32api.SetCursorPos((int(ox+cx), int(oy+cy)))
print("cursor readback A:", win32api.GetCursorPos())

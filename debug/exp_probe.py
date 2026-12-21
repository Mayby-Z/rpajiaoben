# -*- coding: utf-8 -*-
"""对照实验：恢复列表页 -> 打印屏幕/窗口几何 -> 不搜索直接点新建 -> 抓 status。"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser, matched_browser_windows
from src.automator import get_browser_session, select_existing_page

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)

# 屏幕几何
import win32api, win32gui
print("SCREEN:", win32api.GetSystemMetrics(0), "x", win32api.GetSystemMetrics(1),
      "virtual:", win32api.GetSystemMetrics(76), win32api.GetSystemMetrics(77),
      win32api.GetSystemMetrics(78), win32api.GetSystemMetrics(79))
wins = matched_browser_windows(site)
for w in wins[:3]:
    print("WIN hwnd", w["hwnd"], "rect", win32gui.GetWindowRect(w["hwnd"]),
          "client", win32gui.ClientToScreen(w["hwnd"], (0, 0)))

def mainf_ready():
    for _ in range(16):
        f = next((x for x in pg.frames if x.name == "mainframe"), None)
        if f:
            try:
                if f.locator("#cname").count() > 0:
                    return f
            except Exception:
                pass
        time.sleep(0.4)
    return None

mainf = mainf_ready()
if not mainf:
    print("restore via goto")
    pg.goto(site.start_url, wait_until="domcontentloaded", timeout=20000)
    mainf = mainf_ready()
print("mainf:", mainf.url[:95] if mainf else None)
if not mainf:
    print("NO MAINFRAME"); sys.exit(2)

top = pg.evaluate("""() => ({sx:screenX,sy:screenY,ow:outerWidth,iw:innerWidth,oh:outerHeight,ih:innerHeight,dpr:devicePixelRatio})""")
print("TOP GEO:", top)

# 顶层 iframe 的偏移
ifr = pg.evaluate("""() => Array.from(document.querySelectorAll('iframe')).map(f=>{
  const r=f.getBoundingClientRect(); return {id:f.id,name:f.name,x:r.x,y:r.y,w:r.width,h:r.height};
})""")
print("IFRAMES:", ifr)

caps = []
pg.on("response", lambda r: caps.append((r.status, r.url.split("?")[0])) if "create_process" in r.url or "task.do" in r.url else None)

btn = mainf.locator(site.selectors["new_button"]).first
btn.scroll_into_view_if_needed(timeout=8000)
box = btn.bounding_box()
print("BOX:", box)

# 直接 Playwright 点击（不搜索）
print(">>> PLAYWRIGHT CLICK (no search)")
try:
    btn.click(timeout=10000)
except Exception as e:
    print("click err:", repr(e)[:90])
time.sleep(3.5)
print("CAPS:", caps)
print("page:", pg.url[:110], "frames:", [f.name for f in pg.frames])
found = any((lambda: True)() for _ in [])
for f in pg.frames:
    try:
        if f.locator("form#djForm").count() > 0:
            found = True
    except Exception:
        pass
print("FORM FOUND:", found)

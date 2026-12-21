# -*- coding: utf-8 -*-
"""A/B 实验(干净版)：真实 OS 鼠标点击按钮，抓 create_process 状态码。"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser, matched_browser_windows
from src.automator import get_browser_session, select_existing_page

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")

# 连接（自动授权）；本脚本不提前抢焦点
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)

# 若不在列表页，goto 一次恢复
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
    print("not on list, goto once")
    pg.goto(site.start_url, wait_until="domcontentloaded", timeout=20000)
    mainf = mainf_ready()
print("mainf:", mainf.url[:95] if mainf else None)
if not mainf:
    print("NO MAINFRAME"); sys.exit(2)

try:
    mainf.locator("#cname").fill("精华霜")
    mainf.locator("#search").click(timeout=10000)
    time.sleep(2)
except Exception as e:
    print("search err:", repr(e)[:90])

btn = mainf.locator(site.selectors["new_button"]).first
print("btn:", btn.count(), btn.is_visible() if btn.count() else False)
btn.scroll_into_view_if_needed(timeout=8000)
time.sleep(0.5)
box = btn.bounding_box()
print("box:", box)
if not box:
    print("NO BOX"); sys.exit(2)

# 顶层视口原点（iframe 里的 screen/outer 值不可靠，必须从顶层取）
top = pg.evaluate("""() => ({
  sx: window.screenX, sy: window.screenY,
  ow: window.outerWidth, iw: window.innerWidth,
  oh: window.outerHeight, ih: window.innerHeight, dpr: window.devicePixelRatio
})""")
print("top geometry:", top)
vx = box["x"] + box["width"] / 2
vy = box["y"] + box["height"] / 2
origin_x = top["sx"] + (top["ow"] - top["iw"]) / 2
origin_y = top["sy"] + (top["oh"] - top["ih"])
sx = int(origin_x + vx * top["dpr"])
sy = int(origin_y + vy * top["dpr"])
print(f"viewport center=({vx:.0f},{vy:.0f}) origin=({origin_x:.0f},{origin_y:.0f}) => screen=({sx},{sy})")

caps = []
pg.on("response", lambda r: caps.append((r.status, r.url.split("?")[0])) if "create_process" in r.url or "task.do" in r.url else None)

import win32gui, win32api, win32con
wins = matched_browser_windows(site)
if wins:
    h = wins[0]["hwnd"]
    try:
        win32gui.ShowWindow(h, 5)
        win32gui.SetForegroundWindow(h)
    except Exception as e:
        print("focus err:", repr(e)[:60])
time.sleep(0.6)

win32api.SetCursorPos((sx, sy))
time.sleep(0.4)
win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
time.sleep(0.1)
win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
print("REAL CLICK at", (sx, sy))
time.sleep(3.5)

print("=== CAPTURES ===")
for c in caps:
    print(c)
print("page:", pg.url[:110])
print("frames:", [f.name for f in pg.frames])
found = False
for f in pg.frames:
    try:
        if f.locator("form#djForm").count() > 0:
            found = True
            print("FORM in frame", f.name)
    except Exception:
        pass
print("FORM FOUND:", found)
pg.screenshot(path=str(ROOT / "debug" / "diag_out" / "real_click2.png"), full_page=True, timeout=5000)
print("saved screenshot")

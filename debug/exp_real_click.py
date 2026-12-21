# -*- coding: utf-8 -*-
"""受控实验：用 win32api 真实鼠标点击“化妆品检验申请”，抓 create_process 状态码。

对比目标是 Playwright locator.click()（合成事件，站点 400）。
真实鼠标 = OS 级输入，isTrusted=true。只点一次，避免打坏会话。
"""
import sys, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)

def get_mainf():
    for _ in range(20):
        f = next((x for x in pg.frames if x.name == "mainframe"), None)
        if f:
            try:
                if f.locator("#cname").count() > 0:
                    return f
            except Exception:
                pass
        time.sleep(0.4)
    return None

mainf = get_mainf()
print("mainf:", mainf.url[:95] if mainf else None)
if not mainf:
    print("NO MAINFRAME"); sys.exit(2)

# 先查询一次，让列表出现按钮
try:
    mainf.locator("#cname").fill("精华霜")
    mainf.locator("#search").click(timeout=10000)
    time.sleep(2)
except Exception as e:
    print("search err:", repr(e)[:90])

btn = mainf.locator(site.selectors["new_button"]).first
print("btn count/visible:", btn.count(), btn.is_visible() if btn.count() else False)

# 拿按钮在视口中的坐标（Playwright 已换算为相对顶层页面视口）
box = btn.bounding_box()
print("bounding_box:", box)
if not box:
    print("no bounding box"); sys.exit(2)
vx = box["x"] + box["width"] / 2
vy = box["y"] + box["height"] / 2

import win32gui, win32api, win32con
from src.browser import matched_browser_windows
wins = matched_browser_windows(site)
print("matched windows:", [(w["hwnd"], w["title"][:40]) for w in wins[:3]])

# 顶层窗口客户区 (0,0) 的屏幕坐标 = ClientToScreen(hwnd, (0,0))
hwnd = wins[0]["hwnd"]
origin = win32gui.ClientToScreen(hwnd, (0, 0))
print("client origin screen:", origin)
sx = int(origin[0] + vx)
sy = int(origin[1] + vy)
print("viewport center:", (vx, vy), "=> CLICK SCREEN XY:", sx, sy)

# 抓响应
caps = []
pg.on("response", lambda r: caps.append((r.status, r.url[:120])) if "create_process" in r.url or "task.do" in r.url else None)

# 置前 Chrome 窗口并真实点击
if wins:
    import win32con as wc
    h = wins[0]["hwnd"]
    try:
        win32gui.ShowWindow(h, 5); win32gui.SetForegroundWindow(h)
    except Exception as e:
        print("focus err:", repr(e)[:60])
time.sleep(0.4)
win32api.SetCursorPos((sx, sy))
time.sleep(0.3)
win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
time.sleep(0.08)
win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
print("real click done")
time.sleep(3)

print("=== CAPTURES ===")
for c in caps:
    print(c)
print("final page url:", pg.url[:110])
print("frames:", [f.name for f in pg.frames])
found = False
for f in pg.frames:
    try:
        if f.locator("form#djForm").count() > 0:
            found = True
    except Exception:
        pass
print("FORM FOUND:", found)
pg.screenshot(path=str(ROOT/"debug"/"diag_out"/"real_click.png"), full_page=True, timeout=5000)
print("screenshot saved")

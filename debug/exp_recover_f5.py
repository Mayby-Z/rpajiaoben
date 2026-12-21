# -*- coding: utf-8 -*-
"用真实 F5 按键恢复白屏页面（模拟人工刷新），检查 mainframe 是否回来。"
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
print("before:", pg.url[:100])

import win32gui, win32api, win32con
VK_F5 = 0x74
wins = matched_browser_windows(site)
if wins:
    h = wins[0]["hwnd"]
    try:
        win32gui.ShowWindow(h, 5)
        win32gui.SetForegroundWindow(h)
    except Exception as e:
        print("focus err:", repr(e)[:60])
time.sleep(0.5)
print("send real F5")
win32api.keybd_event(VK_F5, 0, 0, 0)
win32api.keybd_event(VK_F5, 0, win32con.KEYEVENTF_KEYUP, 0)

# 等待 mainframe 就绪
def mainf_ready():
    for _ in range(40):
        f = next((x for x in pg.frames if x.name == "mainframe"), None)
        if f:
            try:
                if f.locator("#cname").count() > 0:
                    return f
            except Exception:
                pass
        time.sleep(0.5)
    return None

mainf = mainf_ready()
print("after F5:", pg.url[:100])
print("mainf:", mainf.url[:95] if mainf else None)
body = -1
try:
    body = pg.evaluate("()=>document.body?document.body.innerText.length:-1")
except Exception as e:
    print("eval err:", repr(e)[:60])
print("bodylen:", body, "frames:", [f.name for f in pg.frames])

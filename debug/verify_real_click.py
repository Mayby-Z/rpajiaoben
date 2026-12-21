# -*- coding: utf-8 -*-
"""验证新逻辑：真实鼠标点新建 -> 是否进入申请表 form#djForm。"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page, WebAutomator
from src.models import Bill

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
print("real_mouse_click:", site.real_mouse_click)

_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)

def mainf_ready():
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

mainf = mainf_ready()
print("mainf:", mainf.url[:95] if mainf else None)
if not mainf:
    print("NO MAINFRAME"); sys.exit(2)

# 查询
try:
    mainf.locator("#cname").fill("精华霜")
    mainf.locator("#search").click(timeout=10000)
    time.sleep(2)
    print("searched")
except Exception as e:
    print("search err:", repr(e)[:90])

caps = []
pg.on("response", lambda r: caps.append((r.status, r.url.split("?")[0])) if "create_process" in r.url else None)

auto = WebAutomator(site, Bill(product_name="精华霜"), ROOT/"screenshots"/"debug", ROOT/"dist"/"debug")
print(">>> _click_real on new_button")
try:
    auto._click_real(pg, site.selectors["new_button"], "新建按钮", "new_button")
    print("_click_real returned")
except Exception as e:
    print("click err:", repr(e)[:120])

time.sleep(4)
print("caps:", caps)
print("page:", pg.url[:110], "frames:", [f.name for f in pg.frames])
found = False
for f in pg.frames:
    try:
        if f.locator("form#djForm").count() > 0:
            found = True
            print("FORM in frame", f.name, f.url[:90])
    except Exception:
        pass
print("FORM FOUND:", found)
pg.screenshot(path=str(ROOT/"debug"/"diag_out"/"verify_real_click.png"), full_page=True, timeout=5000)
print("saved screenshot")

# -*- coding: utf-8 -*-
"""对照：Playwright 点击新建，完整抓响应/请求失败/导航。"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page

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
f.locator("#cname").fill("精华霜")
f.locator("#search").click(timeout=10000)
time.sleep(2)
print("before url:",pg.url[:90])

caps=[]
pg.on("response",lambda r: caps.append(("R",r.status,r.url[:130])) if "task.do" in r.url else None)
pg.on("requestfailed",lambda r: caps.append(("F",str(r.failure)[:60],r.url[:100])) if "task.do" in r.url else None)

btn=f.locator(site.selectors["new_button"]).first
print("clicking via Playwright...")
btn.click(timeout=10000)
for i in range(10):
    time.sleep(0.5)
    if caps: break
time.sleep(2)
print("CAPS:",caps)
print("after url:",pg.url[:110])
print("frames:",[fr.name for fr in pg.frames])
for fr in pg.frames:
    try:
        if fr.locator("form#djForm").count()>0: print("FORM FOUND",fr.name)
    except Exception:pass

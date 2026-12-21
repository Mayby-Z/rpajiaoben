# -*- coding: utf-8 -*-
"""抓 menu.do 导航响应：状态码 + 响应体，判断会话是否被站点拦截。"""
import sys, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page

site = SiteConfig.load(Path(__file__).resolve().parent.parent / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)

caps = []
def on_resp(r):
    if ".do" in r.url or ".jsp" in r.url:
        c = {"status": r.status, "url": r.url[:200]}
        try:
            c["body"] = r.text()[:400]
        except Exception as e:
            c["err"] = str(e)[:60]
        caps.append(c)
pg.on("response", on_resp)

try:
    resp = pg.goto(site.start_url, wait_until="domcontentloaded", timeout=20000)
    print("goto resp status:", resp.status if resp else None, "->", pg.url[:110])
except Exception as e:
    print("goto exc:", repr(e)[:120])
time.sleep(3)
print("=== RESPONSES (captured during goto) ===")
print(json.dumps(caps, ensure_ascii=False, indent=2)[:4000])
try:
    print("final URL:", pg.url[:110])
    print("final frames:", [f.url[:90] for f in pg.frames])
except Exception as e:
    print("final-read exc:", repr(e)[:80])

# -*- coding: utf-8 -*-
"""受控诊断：到申请表 -> 点检验类型按钮 -> 抓弹窗 URL/状态/内容/JS。"""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page, WebAutomator
from src.models import Bill

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)

bill = Bill(product_name="精华霜")
auto = WebAutomator(site, bill, ROOT / "screenshots" / "debug", ROOT / "dist" / "debug")

# 若已在申请表则复用，否则走查询+新建
def on_form():
    return any(f.locator("form#djForm").count() > 0 for f in pg.frames if True)

form = None
for f in pg.frames:
    try:
        if f.locator("form#djForm").count() > 0:
            form = f; break
    except Exception:
        pass
if form is None:
    print(">> 未在申请表，走查询+新建")
    mainf = next((f for f in pg.frames if f.name == "mainframe"), None)
    if not mainf:
        print("NO MAINFRAME"); sys.exit(2)
    mainf.locator("#cname").fill("精华霜")
    mainf.locator("#search").click(timeout=10000)
    time.sleep(2)
    auto._click_real(pg, site.selectors["new_button"], "新建", "new_button")
    for _ in range(20):
        for f in pg.frames:
            try:
                if f.locator("form#djForm").count() > 0:
                    form = f; break
            except Exception:
                pass
        if form: break
        time.sleep(0.5)
print("form:", form.url[:100] if form else None)
if not form: print("NO FORM"); sys.exit(2)

# 检验类型按钮信息
sel = site.selectors["test_requirement"]  # #addJYJX_00000001
btn = form.locator(sel).first
print("btn count:", btn.count())
if btn.count():
    info = btn.evaluate("""el=>({
      outer:el.outerHTML.slice(0,600),
      onclick:el.getAttribute('onclick'),
      type:el.type, value:el.value,
      parent:el.parentElement?el.parentElement.outerHTML.slice(0,500):null
    })""")
    print("BTN INFO:", json.dumps(info, ensure_ascii=False, indent=2)[:2000])

# 抓响应
caps = []
pg.on("response", lambda r: caps.append((r.status, r.url[:180])) if "selectjg_xm" in r.url else None)

print(">> 点检验类型按钮 (CDP 底层)")
auto._click_real(pg, sel, "检验类型", "test_requirement")
for i in range(20):
    time.sleep(0.5)
    if caps: break
print("CAPS:", json.dumps(caps, ensure_ascii=False)[:1200])
print("page:", pg.url[:110])
for f in pg.frames:
    if "selectjg_xm" in f.url:
        print("DIALOG FRAME:", f.url[:180])
        body = f.evaluate("()=>document.body?document.body.innerText:''")
        print("  bodylen:", len(body), "head:", repr(body[:200]))
        print("  #manager-tree:", f.locator("#manager-tree").count())
        print("  itocheckbox:", f.locator("div[id^=itocheckbox]").count())

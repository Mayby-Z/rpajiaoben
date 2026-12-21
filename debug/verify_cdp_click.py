# -*- coding: utf-8 -*-
"""验证新版 _click_real（CDP 底层原生点击）点查询/查看按钮是否生效。不跑流程。"""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page, WebAutomator
from src.models import Bill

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

caps=[]
def on_resp(r):
    if ".do" in r.url: caps.append((r.status,r.url.split("?")[0]))
pg.on("response",on_resp)

auto=WebAutomator(site,Bill(product_name="精华霜"),ROOT/"screenshots"/"debug",ROOT/"dist"/"debug")

# 1) 点“查询”
print(">>> 1) CDP 底层点击：查询按钮")
f.evaluate("""()=>{window.__ev=[];document.querySelector('#search').addEventListener(
  'click',e=>window.__ev.push({t:'click',isTrusted:e.isTrusted}),true);}""")
try:
    auto._click_real(pg,"#search","查询按钮","search_button")
except Exception as e: print("click err",repr(e)[:100])
time.sleep(2.5)
print("   DOM events:",json.dumps(f.evaluate("()=>window.__ev"),ensure_ascii=False))
print("   responses:",caps[-3:])

# 2) 点“查看”（列表第一行链接），只读打开，不做任何修改/提交
print(">>> 2) CDP 底层点击：查看链接")
view=f.locator("a:has-text('查看')").first
print("   count:",f.locator("a:has-text('查看')").count(),"visible:",view.is_visible())
before=len(caps)
try:
    from src.realmouse import cdp_click_locator
    p=cdp_click_locator(pg,view)
    print("   clicked at",p)
except Exception as e: print("   click err",repr(e)[:100])
time.sleep(3)
print("   new responses:",caps[before:])
print("   page:",pg.url[:100])
print("   all pages:",[p.url[:80] for c in b.contexts for p in c.pages])
pg.screenshot(path=str(ROOT/"debug"/"diag_out"/"cdp_click_view.png"),full_page=True,timeout=5000)
print("saved screenshot")

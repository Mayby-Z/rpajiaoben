# -*- coding: utf-8 -*-
"""诊断检验项目弹窗 iframe 为何空白：抓 reload 的状态码/响应头/响应体。"""
import sys, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pages = [p for c in b.contexts for p in c.pages]
pg = next((p for p in pages if "create_process" in p.url), None)
if not pg:
    print("NO FORM PAGE"); sys.exit(2)

f = next((x for x in pg.frames if x.name == "winbox_frame"), None)
print("dialog url:", f.url[:200] if f else None)
if not f:
    sys.exit(2)
print("current body len:", len(f.evaluate("()=>document.body?document.body.innerText:''")))

# 用 page.on(response) 抓 reload / goto 的状态码与响应体
caps = []
def on_resp(r):
    if "selectjg_xm" in r.url:
        item = {"status": r.status, "url": r.url[:220]}
        try:
            hdrs = r.headers
            item["headers"] = {k: v for k, v in hdrs.items() if k.lower() in ("referer", "cookie", "content-type")}
        except Exception as e:
            item["hdr_err"] = str(e)[:60]
        try:
            item["body"] = r.text()[:300]
        except Exception as e:
            item["body_err"] = str(e)[:60]
        caps.append(item)
pg.on("response", on_resp)

# 在 iframe 上下文里读它的 location.href 和 document.referrer
print("frame info:", json.dumps(f.evaluate("""()=>({
  href:location.href, referrer:document.referrer,
  ready:document.readyState, bodylen:document.body?document.body.innerHTML.length:0
})"""), ensure_ascii=False)[:600])

# 尝试用 iframe 的 contentWindow.location.reload()
print(">> reload iframe")
try:
    f.evaluate("()=>location.reload()")
except Exception as e:
    print("reload via eval err:", str(e)[:80])
time.sleep(4)
print("CAPS:", json.dumps(caps, ensure_ascii=False, indent=2)[:2500])
f2 = next((x for x in pg.frames if x.name == "winbox_frame"), None)
if f2:
    print("after reload bodylen:", len(f2.evaluate("()=>document.body?document.body.innerText:''")))
    print("manager-tree:", f2.locator("#manager-tree").count(), "checkboxes:", f2.locator("div[id^=itocheckbox]").count())

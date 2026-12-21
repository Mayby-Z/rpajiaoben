# -*- coding: utf-8 -*-
"""抓 iframe document 请求的完整 headers，并与页面 fetch 对比，定位服务端 400 原因。"""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session
from src import realmouse

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))

pg = None
for c in b.contexts:
    for p in c.pages:
        try:
            if p.locator("form#djForm").count() > 0: pg = p; break
        except Exception: pass
    if pg: break
if not pg: print("NO FORM"); sys.exit(2)
f = next((x for x in pg.frames if x.locator("#addJYJX_00000001").count() > 0), pg.main_frame)

f.evaluate("""()=>{try{jQuery.colorbox.close()}catch(e){}try{parent.jQuery.colorbox.close()}catch(e){}
  for(const s of ['#winbox','#colorbox','#cboxOverlay'])try{document.querySelectorAll(s).forEach(e=>e.remove())}catch(e){}}""")
time.sleep(0.4)

cdp = ctx.new_cdp_session(pg)
reqs = []
def on_req(e):
    if "selectjg" in e["request"]["url"]:
        reqs.append({"url": e["request"]["url"][:200], "type": e.get("type"),
                     "headers": e["request"].get("headers", {}),
                     "initiator": e.get("initiator", {})})
cdp.on("Network.requestWillBeSent", on_req)
resp = []
cdp.on("Network.responseReceived", lambda e: resp.append({"status": e["response"]["status"], "url": e["response"]["url"][:180]}) if "selectjg" in e["response"]["url"] else None)
fail = []
cdp.on("Network.loadingFailed", lambda e: fail.append({"err": e.get("errorText"), "id": e["requestId"]}))
cdp.send("Network.enable")

print(">>> 可信点击")
try: realmouse.cdp_click_locator(pg, f.locator("#addJYJX_00000001").first, require_hit=True)
except Exception as e: print("ERR", repr(e)[:150])
time.sleep(8)

print("=== REQUEST HEADERS ===")
for r in reqs: print(json.dumps(r, ensure_ascii=False)[:2500])
print("=== RESPONSES ===", json.dumps(resp, ensure_ascii=False))
print("=== FAILS ===", json.dumps(fail, ensure_ascii=False))

# 对比：页面发一个 fetch 带 iframe headers
cmp = f.evaluate("""async () => {
  const u='/jyxt/itownet/hzp_jy/selectjg_xm_jyjg_find.jsp?type=1&dataid=&elementId=addJYJX_00000001';
  const r=await fetch(u,{credentials:'same-origin',headers:{'Sec-Fetch-Dest':'iframe','Sec-Fetch-Mode':'navigate','Sec-Fetch-Site':'same-origin'}});
  return {status:r.status,len:(await r.text()).length};
}""")
print("=== FETCH WITH IFRAME HEADERS ===", json.dumps(cmp))
cdp.detach()

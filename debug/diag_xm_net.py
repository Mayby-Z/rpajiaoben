# -*- coding: utf-8 -*-
"""CDP Network 域精确抓取检验类型 iframe document 的 HTTP 状态 + 响应体。"""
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

# 清理残留
f.evaluate("""()=>{try{jQuery.colorbox.close()}catch(e){}try{parent.jQuery.colorbox.close()}catch(e){}
  for(const s of ['#winbox','#colorbox','#cboxOverlay'])try{document.querySelectorAll(s).forEach(e=>e.remove())}catch(e){}}""")
time.sleep(0.5)

# CDP Network 域
cdp = ctx.new_cdp_session(pg)
events = []
cdp.on("Network.requestWillBeSent", lambda e: events.append({
    "ev": "req", "id": e["requestId"], "url": e["request"]["url"][:180],
    "type": e.get("type", ""), "initiator": str(e.get("initiator", {}))[:120]
}) if "selectjg" in e["request"]["url"] else None)
cdp.on("Network.responseReceived", lambda e: events.append({
    "ev": "resp", "id": e["requestId"], "url": e["response"]["url"][:180],
    "status": e["response"]["status"], "mime": e["response"].get("mimeType", ""),
    "headers": {k: v for k, v in e["response"].get("headers", {}).items() if k.lower() in ("content-length","content-type","set-cookie")}
}) if "selectjg" in e["response"]["url"] else None)
cdp.on("Network.loadingFailed", lambda e: events.append({
    "ev": "fail", "id": e["requestId"], "error": e.get("errorText", "")
}))
cdp.send("Network.enable")

print(">>> 可信点击")
try:
    print("clicked", realmouse.cdp_click_locator(pg, f.locator("#addJYJX_00000001").first, require_hit=True))
except Exception as e:
    print("CLICK ERR:", repr(e)[:200])
time.sleep(6)

print("=== NETWORK EVENTS ===")
for e in events:
    print(json.dumps(e, ensure_ascii=False)[:400])

# 尝试拿 iframe 响应体（按 requestId）
for e in events:
    if e.get("ev") == "resp" and "selectjg" in e.get("url", ""):
        try:
            body = cdp.send("Network.getResponseBody", {"requestId": e["id"]})
            print("=== RESP BODY ===", "base64" if body.get("base64Encoded") else "text",
                  len(body.get("body", "")), repr(body.get("body", "")[:500]))
        except Exception as ex:
            print("getBody err", repr(ex)[:120])

for fr in pg.frames:
    if "selectjg" in fr.url:
        print("IFRAME FINAL:", fr.url[:160], "html_len:", len(fr.evaluate("()=>document.documentElement?document.documentElement.outerHTML:''")))
cdp.detach()

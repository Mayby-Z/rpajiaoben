# -*- coding: utf-8 -*-
"""A/B 实锤：裸CDP探针(200) -> 挂 Playwright connect_over_cdp -> 再探针。
若变 400，则证明是 Playwright 的 CDP 附着被瑞数检测。"""
import sys, os, json, time, itertools
from pathlib import Path
import websocket

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page

port_file = Path(os.environ["LOCALAPPDATA"]) / "Google" / "Chrome" / "User Data" / "DevToolsActivePort"
lines = port_file.read_text().strip().split("\n")
browser_ws = f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}"
ws = websocket.create_connection(browser_ws, timeout=25, suppress_origin=True)
counter = itertools.count(1)
def send(method, params=None, session=None):
    i = next(counter)
    msg = {"id": i, "method": method, "params": params or {}}
    if session: msg["sessionId"] = session
    ws.send(json.dumps(msg))
    while True:
        r = json.loads(ws.recv())
        if r.get("id") == i: return r.get("result", r.get("error", {}))

targets = send("Target.getTargets")["targetInfos"]
tid = next(t["targetId"] for t in targets if t["type"]=="page" and "jyxt.nmpa.gov.cn" in t.get("url",""))
sid = send("Target.attachToTarget", {"targetId": tid, "flatten": True})["sessionId"]
def probe(tag):
    r = send("Runtime.evaluate", {
        "expression": """(async()=>{
            const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
            if(!s)return {no:1};
            const r=await fetch(s.src,{credentials:'same-origin'});
            return {status:r.status,len:(await r.text()).length};})()""",
        "returnByValue": True, "awaitPromise": True}, session=sid)
    v = r.get("result", {}).get("value")
    print(f"[{tag}] PROBE:", json.dumps(v)); return v

print("=== A: 仅裸CDP ===")
probe("A-before")

print("=== 挂 Playwright connect_over_cdp ===")
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)
print("playwright attached, url:", pg.url[:80])
time.sleep(1)
probe("A-after-pw-attach")

print("=== B: 用 Playwright 自己的 evaluate 探针 ===")
r = pg.evaluate("""async()=>{
  const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
  if(!s)return {no:1};const r=await fetch(s.src,{credentials:'same-origin'});
  return {status:r.status,len:(await r.text()).length};}""")
print("[B-pw-evaluate]", json.dumps(r))

ws.close()

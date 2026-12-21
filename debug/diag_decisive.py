# -*- coding: utf-8 -*-
"""决定性：Playwright附着后，裸CDP通道是否仍干净？
A: 裸CDP探针 -> B: 挂Playwright -> C: 裸CDP探针 + Playwright探针 -> D: 裸CDP点击弹窗。"""
import sys, os, json, time, itertools
from pathlib import Path
import websocket

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.browser import debug_auth_prompt_windows, auto_accept_debug_prompt
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session

for w in debug_auth_prompt_windows():
    auto_accept_debug_prompt(w)

pf = Path(os.environ["LOCALAPPDATA"])/"Google"/"Chrome"/"User Data"/"DevToolsActivePort"
lines = pf.read_text().strip().split("\n")
url = f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}"
ws = None
for _ in range(3):
    try:
        ws = websocket.create_connection(url, timeout=30, suppress_origin=True); break
    except Exception as e:
        print("ws retry", repr(e)[:80]); time.sleep(2)
if not ws: print("WS FAIL"); sys.exit(2)
c = itertools.count(1)
def send(m,p=None,s=None):
    i=next(c); d={"id":i,"method":m,"params":p or {}}
    if s: d["sessionId"]=s
    ws.send(json.dumps(d))
    while True:
        r=json.loads(ws.recv())
        if r.get("id")==i: return r.get("result", r.get("error", {}))
targets=send("Target.getTargets")["targetInfos"]
tid=next(t["targetId"] for t in targets if t["type"]=="page" and "jyxt.nmpa.gov.cn" in t.get("url",""))
sid=send("Target.attachToTarget",{"targetId":tid,"flatten":True})["sessionId"]
def ev(expr,ap=False):
    r=send("Runtime.evaluate",{"expression":expr,"returnByValue":True,"awaitPromise":ap},session=sid)
    return r.get("result",{}).get("value")
def probe(tag):
    v=ev("""(async()=>{const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
      if(!s)return {no:1};const r=await fetch(s.src,{credentials:'same-origin'});
      return {status:r.status,len:(await r.text()).length};})()""",True)
    print(f"[{tag}] 裸CDP探针:",json.dumps(v))

print("=== A: 裸CDP（无Playwright） ==="); probe("A")
print("=== B: 挂 Playwright ===")
site=SiteConfig.load(ROOT/"config"/"jyxt_preset.json")
try:
    _,b,ctx=get_browser_session(site,ensure_cdp_browser(site),log=lambda m:print("[LOG]",m))
    pg=next((p for cc in b.contexts for p in cc.pages if "jyxt.nmpa.gov.cn" in p.url),None)
    print("  PW attached:",bool(pg))
    time.sleep(1)
    probe("C-裸CDP探针(PW已附着)")
    if pg:
        r=pg.evaluate("""async()=>{const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
          if(!s)return {no:1};const r=await fetch(s.src,{credentials:'same-origin'});
          return {status:r.status,len:(await r.text()).length};}""")
        print("  PW探针:",json.dumps(r))
        print("  PW窗口痕迹:",json.dumps(pg.evaluate("Object.getOwnPropertyNames(window).filter(k=>/playwright|pw|utility|cdp|selenium|webdriver/i.test(k)).slice(0,30)")))
except Exception as e:
    print("  PW ERR:",repr(e)[:200])
ws.close()

# -*- coding: utf-8 -*-
"""决定性区分：CDP附着检测 vs 频率风控。
裸CDP ws 常连 -> 探针 -> 挂 Playwright(短超时) -> 立刻探针 + 查注入痕迹。"""
import sys, os, json, time, itertools
from pathlib import Path
import websocket

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser, debug_auth_prompt_windows, auto_accept_debug_prompt
from src.automator import get_browser_session

# 清理授权弹窗
for w in debug_auth_prompt_windows(): auto_accept_debug_prompt(w)

pf = Path(os.environ["LOCALAPPDATA"])/"Google"/"Chrome"/"User Data"/"DevToolsActivePort"
lines = pf.read_text().strip().split("\n")
ws = websocket.create_connection(f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}", timeout=25, suppress_origin=True)
c = itertools.count(1)
def send(m, p=None, s=None):
    i=next(c); d={"id":i,"method":m,"params":p or {}}
    if s: d["sessionId"]=s
    ws.send(json.dumps(d))
    while True:
        r=json.loads(ws.recv())
        if r.get("id")==i: return r.get("result", r.get("error", {}))
targets=send("Target.getTargets")["targetInfos"]
tid=next(t["targetId"] for t in targets if t["type"]=="page" and "jyxt.nmpa.gov.cn" in t.get("url",""))
sid=send("Target.attachToTarget",{"targetId":tid,"flatten":True})["sessionId"]
def ev(expr, ap=False):
    r=send("Runtime.evaluate",{"expression":expr,"returnByValue":True,"awaitPromise":ap},session=sid)
    return r.get("result",{}).get("value")
def probe(tag):
    v=ev("""(async()=>{const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
      if(!s)return {no:1};const r=await fetch(s.src,{credentials:'same-origin'});
      return {status:r.status,len:(await r.text()).length};})()""",True)
    print(f"[{tag}] PROBE:",json.dumps(v))

print("=== 1) 裸CDP基线 ===")
probe("baseline")
print("  window痕迹:", json.dumps(ev("Object.getOwnPropertyNames(window).filter(k=>/playwright|pw|utility|cdp|selenium|webdriver/i.test(k)).slice(0,30)")))

print("=== 2) 挂 Playwright connect_over_cdp ===")
site=SiteConfig.load(ROOT/"config"/"jyxt_preset.json")
try:
    _,b,ctx=get_browser_session(site,ensure_cdp_browser(site),log=lambda m:print("[LOG]",m))
    print("  PW attached OK")
    time.sleep(1)
    probe("right-after-PW-attach")
    pg=next((p for cc in b.contexts for p in cc.pages if "jyxt.nmpa.gov.cn" in p.url),None)
    if pg:
        print("  PW窗口痕迹:",json.dumps(pg.evaluate("Object.getOwnPropertyNames(window).filter(k=>/playwright|pw|utility|cdp|selenium|webdriver/i.test(k)).slice(0,30)")))
        print("  PW navigator.webdriver:",pg.evaluate("navigator.webdriver"))
except Exception as e:
    print("  PW attach ERR:",repr(e)[:200])
ws.close()

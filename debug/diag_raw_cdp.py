# -*- coding: utf-8 -*-
"""决定性实验：裸 CDP WebSocket（不 Runtime.enable/Page.enable）是否被瑞数放行。

假设：Playwright connect_over_cdp 会 Runtime.enable + 注入 utility world，
瑞数检测到 DevTools 附着后把会话标记为自动化，之后所有请求 400 空白。
裸 CDP 只发 Runtime.evaluate / Input.dispatchMouseEvent，不 enable 域，
理论上不触发 DevTools 检测。
"""
import sys, os, json, time, itertools
from pathlib import Path
import websocket

port_file = Path(os.environ["LOCALAPPDATA"]) / "Google" / "Chrome" / "User Data" / "DevToolsActivePort"
lines = port_file.read_text().strip().split("\n")
port, ws_path = lines[0].strip(), lines[1].strip()
browser_ws = f"ws://127.0.0.1:{port}{ws_path}"
print("browser ws:", browser_ws[:100])

ws = websocket.create_connection(browser_ws, timeout=25, suppress_origin=True)
counter = itertools.count(1)

def send(method, params=None, session=None):
    i = next(counter)
    msg = {"id": i, "method": method, "params": params or {}}
    if session:
        msg["sessionId"] = session
    ws.send(json.dumps(msg))
    while True:
        r = json.loads(ws.recv())
        if r.get("id") == i:
            if "error" in r:
                return {"__error__": r["error"]}
            return r.get("result", {})

targets = send("Target.getTargets")["targetInfos"]
pages = [t for t in targets if t["type"] == "page" and "jyxt.nmpa.gov.cn" in t.get("url", "")]
print("jyxt pages:", [(t["targetId"][:8], t["url"][:80]) for t in pages])
if not pages:
    print("NO JYXT PAGE"); sys.exit(2)
tid = pages[0]["targetId"]
att = send("Target.attachToTarget", {"targetId": tid, "flatten": True})
sid = att.get("sessionId")
print("sessionId:", sid)
if not sid:
    print("ATTACH ERR", att); sys.exit(2)

def ev(expr, await_promise=False):
    r = send("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                 "awaitPromise": await_promise}, session=sid)
    if "__error__" in r: return {"error": str(r["__error__"])[:200]}
    return r.get("result", {}).get("value")

print("=== 环境检测（裸CDP，无 enable） ===")
print("navigator.webdriver:", ev("navigator.webdriver"))
print("playwright痕迹:", ev("""(()=>{
  const ks=Object.getOwnPropertyNames(window).filter(k=>/playwright|pw|cdp|selenium|webdriver/i.test(k));
  return ks.slice(0,30);})()"""))
print("URL:", ev("location.href"))

print("=== 静态资源探针（判断瑞数是否放行） ===")
probe = ev("""(async()=>{
  const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
  if(!s)return {no:1};
  const r=await fetch(s.src,{credentials:'same-origin'});
  return {status:r.status,len:(await r.text()).length};})()""", await_promise=True)
print("PROBE:", json.dumps(probe))

ws.close()

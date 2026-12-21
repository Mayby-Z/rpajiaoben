# -*- coding: utf-8 -*-
"""实锤：裸CDP探针200 -> 发 Runtime.enable/Page.enable/Network.enable -> 探针是否变400。
复现 Playwright connect_over_cdp 的附着副作用，定位瑞数检测点。"""
import sys, os, json, time, itertools
from pathlib import Path
import websocket

port_file = Path(os.environ["LOCALAPPDATA"]) / "Google" / "Chrome" / "User Data" / "DevToolsActivePort"
lines = port_file.read_text().strip().split("\n")
ws = websocket.create_connection(f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}", timeout=25, suppress_origin=True)
c = itertools.count(1)
def send(method, params=None, session=None):
    i = next(c); m = {"id":i,"method":method,"params":params or {}}
    if session: m["sessionId"] = session
    ws.send(json.dumps(m))
    while True:
        r = json.loads(ws.recv())
        if r.get("id")==i: return r.get("result", r.get("error", {}))

targets = send("Target.getTargets")["targetInfos"]
tid = next(t["targetId"] for t in targets if t["type"]=="page" and "jyxt.nmpa.gov.cn" in t.get("url",""))
sid = send("Target.attachToTarget", {"targetId":tid,"flatten":True})["sessionId"]
def probe(tag):
    r = send("Runtime.evaluate", {"expression":"""(async()=>{
      const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
      if(!s)return {no:1};const r=await fetch(s.src,{credentials:'same-origin'});
      return {status:r.status,len:(await r.text()).length};})()""",
      "returnByValue":True,"awaitPromise":True}, session=sid)
    print(f"[{tag}]", json.dumps(r.get("result",{}).get("value")))

print("=== 1) 裸CDP 无 enable ===")
probe("no-enable")
print("=== 2) 发送 Runtime.enable ===")
print("  Runtime.enable ->", str(send("Runtime.enable", session=sid))[:120])
time.sleep(1.5); probe("after-Runtime.enable")
print("=== 3) 发送 Page.enable + Network.enable ===")
print("  Page.enable ->", str(send("Page.enable", session=sid))[:120])
print("  Network.enable ->", str(send("Network.enable", session=sid))[:120])
time.sleep(1.5); probe("after-all-enable")
ws.close()

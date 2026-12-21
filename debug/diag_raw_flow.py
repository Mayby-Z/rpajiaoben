# -*- coding: utf-8 -*-
"""高信息量实验：全程裸CDP（绝不挂Playwright）跑 查询->新建->检验类型弹窗。
验证「去掉Playwright附着痕迹」能否让瑞数放行。每步节流。"""
import sys, os, json, time, threading, itertools
from pathlib import Path
import websocket

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.browser import auto_accept_debug_prompt, debug_auth_prompt_windows

pf = Path(os.environ["LOCALAPPDATA"])/"Google"/"Chrome"/"User Data"/"DevToolsActivePort"
lines = pf.read_text().strip().split("\n")
url = f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}"
stop = threading.Event()
def accepter():
    while not stop.is_set():
        for w in debug_auth_prompt_windows():
            try: auto_accept_debug_prompt(w)
            except Exception: pass
        time.sleep(0.4)
threading.Thread(target=accepter, daemon=True).start()
ws = None
for a in range(4):
    try: ws = websocket.create_connection(url, timeout=20, suppress_origin=True); break
    except Exception as e: print("ws retry", repr(e)[:60]); time.sleep(1)
stop.set()
if not ws: print("WS FAIL"); sys.exit(2)
c = itertools.count(1)
def send(m, p=None, s=None):
    i=next(c); d={"id":i,"method":m,"params":p or {}}
    if s: d["sessionId"]=s
    ws.send(json.dumps(d))
    while True:
        r=json.loads(ws.recv())
        if r.get("id")==i: return r.get("result", r.get("error", {}))
targets=send("Target.getTargets")["targetInfos"]
pages=[x for x in targets if x["type"]=="page" and "jyxt.nmpa.gov.cn" in x.get("url","")]
tid=pages[0]["targetId"]
sid=send("Target.attachToTarget",{"targetId":tid,"flatten":True})["sessionId"]
def ev(expr,ap=False):
    r=send("Runtime.evaluate",{"expression":expr,"returnByValue":True,"awaitPromise":ap},s=sid)
    return r.get("result",{}).get("value")
def click_at(x,y,hover=0.12):
    def d(t,**kw):
        p={"type":t,"x":x,"y":y}; p.update(kw); return send("Input.dispatchMouseEvent",p,s=sid)
    d("mouseMoved",x=x-30,y=y-20)
    for i in range(1,5): d("mouseMoved",x=x-30+30*i/4,y=y-20+20*i/4); time.sleep(0.02)
    d("mouseMoved",x=x,y=y); time.sleep(hover)
    d("mousePressed",button="left",buttons=1,clickCount=1); time.sleep(0.07)
    d("mouseReleased",button="left",buttons=0,clickCount=1)
def center(sel):
    return ev("""(s)=>{const e=document.querySelector(s);if(!e)return null;
      const r=e.getBoundingClientRect();if(r.width<=0)return null;
      const x=r.x+r.width/2,y=r.y+r.height/2,t=document.elementFromPoint(x,y);
      return {x,y,hit:!!t&&(t===e||e.contains(t))};}""",False) if False else ev(
      "(s)=>{const e=document.querySelector(s);if(!e)return null;const r=e.getBoundingClientRect();if(r.width<=0)return null;const x=r.x+r.width/2,y=r.y+r.height/2,t=document.elementFromPoint(x,y);return {x:x,y:y,hit:!!t&&(t===e||e.contains(t))};}", False) if False else None
def center_of(sel):
    return ev("""(sel)=>{const e=document.querySelector(sel);if(!e)return null;
      const r=e.getBoundingClientRect();if(r.width<=0)return null;
      const x=r.x+r.width/2,y=r.y+r.height/2;const t=document.elementFromPoint(x,y);
      return {x:x,y:y,hit:!!t&&(t===e||e.contains(t))};}""" % () if False else
      "(s)=>{const e=document.querySelector(s);if(!e)return null;const r=e.getBoundingClientRect();if(r.width<=0)return null;const x=r.x+r.width/2,y=r.y+r.height/2,t=document.elementFromPoint(x,y);return {x:x,y:y,hit:!!t&&(t===e||e.contains(t))};}")

def probe(tag):
    v=ev("""(async()=>{const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
      if(!s)return {no:1};const r=await fetch(s.src,{credentials:'same-origin'});
      return {status:r.status,len:(await r.text()).length};})()""",True)
    print(f"  [{tag}] 探针 {json.dumps(v)}")

print("=== 起始 ===", ev("location.href")[:110]); probe("start")

# 用裸CDP在 mainframe 里操作：需要 frame 的 execution context，改用 DOM 穿透：
# 直接用顶层坐标点击 iframe 内的按钮（iframe 内元素坐标需加 iframe 偏移），太复杂。
# 简化：先在顶层页面用 evaluate 找到 mainframe 内文档（同源可访问）
def frame_ev(expr, ap=False):
    # 通过 mainframe iframe 的 contentWindow 执行
    wrapped = "(function(){const f=document.getElementById('mainframe');const w=f?f.contentWindow:window; const d=w.document; return (function(){%s}).call(w);})()" % expr
    return ev(wrapped, ap)

print("MAINFRAME cname:", frame_ev("return d.querySelector('#cname')?1:0;"))

# 填查询框（用真实键盘输入）
frame_ev("const e=d.querySelector('#cname'); if(e){e.focus(); e.value='';} return 1;")
send("Input.insertText", {"text": "斑小将柔光缎采绒雾唇膏#520"}, s=sid)
time.sleep(0.6)
pt = frame_ev("""const e=d.querySelector('#search');const r=e.getBoundingClientRect();
  const f=document.getElementById('mainframe').getBoundingClientRect();
  const x=f.x+r.x+r.width/2,y=f.y+r.y+r.height/2;
  return {x:x,y:y};""")
print("SEARCH PT:", json.dumps(pt))
if pt: click_at(pt["x"], pt["y"])
time.sleep(3)
probe("after-search")
print("URL:", ev("location.href")[:110])

ws.close()

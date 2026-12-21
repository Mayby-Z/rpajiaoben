# -*- coding: utf-8 -*-
"""决定性方案验证：裸CDP(无Playwright附着) + 自动授权同进程配合，
在干净申请页里用 Input.dispatchMouseEvent 点检验类型，看 iframe 是否 200。"""
import sys, os, json, time, threading, itertools
from pathlib import Path
import websocket

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.browser import auto_accept_debug_prompt, debug_auth_prompt_windows

pf = Path(os.environ["LOCALAPPDATA"])/"Google"/"Chrome"/"User Data"/"DevToolsActivePort"
lines = pf.read_text().strip().split("\n")
url = f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}"

# 后台线程持续点掉授权弹窗（与连接线程同进程）
stop = threading.Event()
def accepter():
    while not stop.is_set():
        for w in debug_auth_prompt_windows():
            try: auto_accept_debug_prompt(w)
            except Exception: pass
        time.sleep(0.35)
t = threading.Thread(target=accepter, daemon=True); t.start()

ws = None
for attempt in range(4):
    try:
        ws = websocket.create_connection(url, timeout=20, suppress_origin=True)
        print("WS CONNECTED on attempt", attempt); break
    except Exception as e:
        print("ws retry", attempt, repr(e)[:80]); time.sleep(1)
stop.set()
if not ws:
    print("WS FAIL"); sys.exit(2)

c = itertools.count(1)
def send(m, p=None, s=None):
    i = next(c); d = {"id":i,"method":m,"params":p or {}}
    if s: d["sessionId"] = s
    ws.send(json.dumps(d))
    while True:
        r = json.loads(ws.recv())
        if r.get("id") == i: return r.get("result", r.get("error", {}))

targets = send("Target.getTargets")["targetInfos"]
pages = [x for x in targets if x["type"]=="page" and "jyxt.nmpa.gov.cn" in x.get("url","")]
print("pages:", [(x["targetId"][:8], x["url"][:75]) for x in pages])
# 选申请表页
form = next((x for x in pages if "create_process" in x.get("url","")), None)
tid = (form or pages[0])["targetId"]
sid = send("Target.attachToTarget", {"targetId":tid, "flatten":True})["sessionId"]
print("attached session", sid, "is_form_page:", bool(form))

def ev(expr, ap=False):
    r = send("Runtime.evaluate", {"expression":expr, "returnByValue":True, "awaitPromise":ap}, s=sid)
    return r.get("result", {}).get("value")

print("URL:", ev("location.href"))
print("FORM:", ev("document.querySelectorAll('form#djForm').length"))
print("webdriver:", ev("navigator.webdriver"))

# 静态探针
probe = ev("""(async()=>{const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
  if(!s)return {no:1};const r=await fetch(s.src,{credentials:'same-origin'});
  return {status:r.status,len:(await r.text()).length};})()""", True)
print("STATIC PROBE:", json.dumps(probe))

# 找检验类型按钮坐标
hit = ev("""(()=>{
  const e=document.getElementById('addJYJX_00000001'); if(!e)return null;
  const r=e.getBoundingClientRect(); const x=r.x+r.width/2,y=r.y+r.height/2;
  const t=document.elementFromPoint(x,y);
  return {x,y,w:r.width,h:r.height,hit:!!t&&(t===e||e.contains(t)),hitTag:t?t.tagName:'',hitId:t?t.id:''};})()""")
print("BTN HIT:", json.dumps(hit))

if hit and hit.get("hit"):
    x, y = hit["x"], hit["y"]
    # 监听导航/响应事件（不 enable Network 域，避免附着痕迹；仅用 framenavigated 不可得，改轮询 frames）
    def dispatch(etype, **kw):
        p = {"type":etype,"x":x,"y":y}; p.update(kw)
        return send("Input.dispatchMouseEvent", p, s=sid)
    dispatch("mouseMoved", x=x-30, y=y-20)
    for i in range(1,5): dispatch("mouseMoved", x=x-30+30*i/4, y=y-20+20*i/4); time.sleep(0.02)
    dispatch("mouseMoved", x=x, y=y); time.sleep(0.15)
    dispatch("mousePressed", button="left", buttons=1, clickCount=1)
    time.sleep(0.08)
    dispatch("mouseReleased", button="left", buttons=0, clickCount=1)
    print("CLICKED", x, y)
    time.sleep(5)
    st = ev("""(()=>{
      const out=[];
      for(const f of document.querySelectorAll('iframe')){
        try{out.push({src:(f.getAttribute('src')||'').slice(0,140),
          bodylen:f.contentDocument&&f.contentDocument.body?f.contentDocument.body.innerText.length:-1,
          boxes:f.contentDocument?f.contentDocument.querySelectorAll("div[id^=itocheckbox]").length:-1});}
        catch(e){out.push({src:(f.getAttribute('src')||'').slice(0,140),err:String(e).slice(0,60)});}
      }
      return out;})()""")
    print("IFRAMES AFTER CLICK:", json.dumps(st, ensure_ascii=False)[:1500])
    # 用裸CDP fetch 弹窗 URL 看状态
    jr = ev("""(async()=>{const u='/jyxt/itownet/hzp_jy/selectjg_xm_jyjg_find.jsp?type=1&dataid=&elementId=addJYJX_00000001';
      const r=await fetch(u,{credentials:'same-origin'});return {status:r.status,len:(await r.text()).length};})()""", True)
    print("XM JSP PROBE:", json.dumps(jr))
ws.close()

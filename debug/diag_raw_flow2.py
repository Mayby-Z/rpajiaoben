# -*- coding: utf-8 -*-
"""决定性可行性验证：全程裸CDP（绝不挂Playwright）走 列表->点新建->表单->检验类型弹窗。"""
import sys, os, json, time, threading, itertools
from pathlib import Path
import websocket

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.browser import auto_accept_debug_prompt, debug_auth_prompt_windows

pf = Path(os.environ["LOCALAPPDATA"])/"Google"/"Chrome"/"User Data"/"DevToolsActivePort"
L = pf.read_text().strip().split("\n")
url = f"ws://127.0.0.1:{L[0].strip()}{L[1].strip()}"
stop = threading.Event()
def acc():
    while not stop.is_set():
        for w in debug_auth_prompt_windows():
            try: auto_accept_debug_prompt(w)
            except Exception: pass
        time.sleep(0.4)
threading.Thread(target=acc, daemon=True).start()
ws=None
for a in range(4):
    try: ws=websocket.create_connection(url,timeout=20,suppress_origin=True); break
    except Exception as e: print("ws retry",repr(e)[:60]); time.sleep(1)
stop.set()
if not ws: print("WS FAIL"); sys.exit(2)
c=itertools.count(1)
def send(m,p=None,s=None):
    i=next(c); d={"id":i,"method":m,"params":p or {}}
    if s: d["sessionId"]=s
    ws.send(json.dumps(d))
    while True:
        r=json.loads(ws.recv())
        if r.get("id")==i: return r.get("result",r.get("error",{}))
targets=send("Target.getTargets")["targetInfos"]
pgs=[x for x in targets if x["type"]=="page" and "jyxt.nmpa.gov.cn" in x.get("url","")]
sid=send("Target.attachToTarget",{"targetId":pgs[0]["targetId"],"flatten":True})["sessionId"]
def ev(expr,ap=False):
    r=send("Runtime.evaluate",{"expression":expr,"returnByValue":True,"awaitPromise":ap},s=sid)
    return r.get("result",{}).get("value")
def fev(body,ap=False):
    """在 mainframe 同源文档里执行，body 里可用 d=document, w=window"""
    expr="(function(){const f=document.getElementById('mainframe');const w=f?f.contentWindow:window;const d=w.document;return (function(){%s}).call(w);})()" % body
    return ev(expr,ap)
def click(x,y,hover=0.15):
    def d(t,**kw):
        p={"type":t,"x":x,"y":y}; p.update(kw); return send("Input.dispatchMouseEvent",p,s=sid)
    d("mouseMoved",x=x-32,y=y-22)
    for i in range(1,5): d("mouseMoved",x=x-32+32*i/4,y=y-22+22*i/4); time.sleep(0.02)
    d("mouseMoved",x=x,y=y); time.sleep(hover)
    d("mousePressed",button="left",buttons=1,clickCount=1); time.sleep(0.07)
    d("mouseReleased",button="left",buttons=0,clickCount=1)
def top_pt(sel):
    """取 mainframe 内元素的顶层视口坐标"""
    return fev("""const e=d.querySelector(%s); if(!e)return null;
      const r=e.getBoundingClientRect(); if(r.width<=0||r.height<=0)return null;
      const f=document.getElementById('mainframe');const fr=f?f.getBoundingClientRect():{x:0,y:0};
      const x=fr.x+r.x+r.width/2, y=fr.y+r.y+r.height/2;
      return {x:x,y:y,w:r.width,h:r.height};"""%json.dumps(sel))
def probe(tag):
    v=ev("""(async()=>{const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
      if(!s)return {no:1};const r=await fetch(s.src,{credentials:'same-origin'});
      return {status:r.status,len:(await r.text()).length};})()""",True)
    print(f"  [{tag}] 探针={json.dumps(v)}")

print("=== START ===", ev("location.href")[:110]); probe("start")
# 1) 回列表页（顶层导航）
start="https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
send("Page.navigate",{"url":start},s=sid)
time.sleep(6)
print("=== 列表页 ===", ev("location.href")[:110]); probe("list")
print("  cname存在:", fev("return d.querySelector('#cname')?1:0;"))

# 2) 真实点击 新建按钮（标题 化妆品检验申请）
pt=top_pt("input[title='化妆品检验申请']")
print("  新建按钮坐标:", json.dumps(pt))
if pt: click(pt["x"],pt["y"])
time.sleep(5)
print("=== 点新建后 URL:", ev("location.href")[:120]); probe("after-new")
print("  FORM#djForm:", ev("document.querySelectorAll('form#djForm').length"))
print("  addJYJX:", ev("document.querySelectorAll('#addJYJX_00000001').length"))

# 3) 点检验类型弹窗（表单在顶层文档）
pt2=ev("""(()=>{const e=document.getElementById('addJYJX_00000001');if(!e)return null;
  const r=e.getBoundingClientRect();const x=r.x+r.width/2,y=r.y+r.height/2;
  const t=document.elementFromPoint(x,y);return {x:x,y:y,hit:!!t&&(t===e||e.contains(t)),hitTag:t?t.tagName:''};})()""")
print("  检验类型按钮:", json.dumps(pt2))
if pt2 and pt2.get("hit"): click(pt2["x"],pt2["y"])
time.sleep(6)
st=ev("""(()=>{const out=[];for(const f of document.querySelectorAll('iframe')){
  try{const d2=f.contentDocument;out.push({src:(f.getAttribute('src')||f.src||'').slice(0,130),
    bodylen:d2&&d2.body?d2.body.innerText.length:-1,
    boxes:d2?d2.querySelectorAll("div[id^=itocheckbox]").length:-1});}
  catch(e){out.push({src:(f.getAttribute('src')||'').slice(0,130),err:String(e).slice(0,60)});}}return out;})()""")
print("=== 弹窗 iframe 状态:", json.dumps(st,ensure_ascii=False)[:1800])
jr=ev("""(async()=>{const u='/jyxt/itownet/hzp_jy/selectjg_xm_jyjg_find.jsp?type=1&dataid=&elementId=addJYJX_00000001';
  const r=await fetch(u,{credentials:'same-origin'});return {status:r.status,len:(await r.text()).length};})()""",True)
print("=== 弹窗JSP探针:", json.dumps(jr)); probe("final")
ws.close()

# -*- coding: utf-8 -*-
"""彻底清理残留 winbox -> 重新可信点击 -> 抓 iframe document 的 HTTP 状态/响应。"""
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
            if p.locator("form#djForm").count() > 0:
                pg = p; break
        except Exception: pass
    if pg: break
if not pg:
    print("NO FORM PAGE"); sys.exit(2)
print("FORM PAGE:", pg.url[:110])
f = next((x for x in pg.frames if x.locator("#addJYJX_00000001").count() > 0), pg.main_frame)

# dump winbox 结构
wb = f.evaluate("""()=>{const w=document.getElementById('winbox');
  if(!w)return null;return {outer:w.outerHTML.slice(0,500), display:getComputedStyle(w).display,
  html:document.body.innerHTML.indexOf('winbox')};}""")
print("WINBOX:", json.dumps(wb, ensure_ascii=False)[:700] if wb else "none")

# 彻底清理：关闭 colorbox + 硬移除 winbox 容器与遮罩（纯清理，非业务交互）
f.evaluate("""()=>{
  try{jQuery.colorbox.close()}catch(e){}
  try{parent.jQuery.colorbox.close()}catch(e){}
  for(const sel of ['#winbox','#colorbox','.colorbox-overlay','#cboxOverlay','.winbox-overlay']){
    try{document.querySelectorAll(sel).forEach(e=>e.remove())}catch(e){}
  }
}""")
time.sleep(0.6)
info = realmouse.hit_info(f.locator("#addJYJX_00000001").first)
print("HIT AFTER CLEAN:", json.dumps(info, ensure_ascii=False)[:400])

# 抓所有 jsp/.do 响应
responses = []
def on_resp(r):
    u = r.url
    if "selectjg" in u or "jyjg" in u.lower() or "xm" in u.lower() and ".jsp" in u:
        try: body = r.body()
        except Exception: body = b"<no body>"
        responses.append({"status": r.status, "url": u[:200],
                          "body_len": len(body), "head": body[:300].decode("utf-8","replace")})
pg.on("response", on_resp)

# 挂 iframe load 事件
pg.on("framenavigated", lambda fr: print("NAV:", fr.url[:150]) if "selectjg" in fr.url else None)

f.evaluate("""()=>{window.__ev=[];const el=document.getElementById('addJYJX_00000001');
  if(el)el.addEventListener('click',e=>window.__ev.push(e.isTrusted),true);}""")

print(">>> CDP 可信点击")
try:
    print("clicked", realmouse.cdp_click_locator(pg, f.locator("#addJYJX_00000001").first, require_hit=True))
except Exception as e:
    print("CLICK ERR:", repr(e)[:250])

time.sleep(5)
print("isTrusted:", f.evaluate("()=>window.__ev"))
print("RESPONSES:", json.dumps(responses, ensure_ascii=False)[:3000])
for fr in pg.frames:
    if "selectjg" in fr.url:
        try:
            print("DIALOG:", fr.url[:150], "body_len:", len(fr.evaluate("()=>document.body?document.body.innerText:''")),
                  "boxes:", fr.locator("div[id^=itocheckbox]").count())
        except Exception as e: print("DIALOG ERR", repr(e)[:80])
pg.screenshot(path=str(ROOT/"debug"/"diag_out"/"xm_deep.png"), full_page=True, timeout=8000)
print("saved")

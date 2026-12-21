# -*- coding: utf-8 -*-
"""连当前浏览器，抓取检验类型弹窗 iframe 的真实响应 + isTrusted 事件。只读诊断。"""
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

# 找含申请表 form#djForm 的页面
pg = None
for c in b.contexts:
    for p in c.pages:
        try:
            if p.locator("form#djForm").count() > 0:
                pg = p
                break
        except Exception:
            pass
    if pg: break
if not pg:
    print("NO FORM PAGE; pages=", [p.url[:90] for c in b.contexts for p in c.pages]); sys.exit(2)
print("FORM PAGE:", pg.url[:120])

# 申请表所在 frame
f = next((x for x in pg.frames if x.locator("#addJYJX_00000001").count() > 0), pg.main_frame)

# 先清残留遮罩
pg.evaluate("()=>{try{jQuery.colorbox.close()}catch(e){}try{parent.jQuery.colorbox.close()}catch(e){}}")
f.evaluate("()=>{try{jQuery.colorbox.close()}catch(e){}}")
time.sleep(0.5)

# 网络响应抓取
responses = []
def on_resp(r):
    if "selectjg_xm" in r.url or "jyjg" in r.url.lower():
        try: body = r.body()[:200]
        except Exception as ex: body = f"<body err {ex}>".encode()
        responses.append({"status": r.status, "url": r.url[:180], "body": body.decode("utf-8", "replace")})
pg.on("response", on_resp)

# isTrusted 监听
f.evaluate("""()=>{window.__ev=[];const el=document.getElementById('addJYJX_00000001');
  if(el)el.addEventListener('click',e=>window.__ev.push(e.isTrusted),true);}""")

btn = f.locator("#addJYJX_00000001").first
print("BTN count:", f.locator("#addJYJX_00000001").count(), "visible:", btn.is_visible())
try:
    info = realmouse.hit_info(btn)
    print("HIT INFO:", json.dumps(info, ensure_ascii=False)[:600])
except Exception as e:
    print("hit err", repr(e)[:120])

print(">>> CDP 可信点击 检验类型按钮")
try:
    pt = realmouse.cdp_click_locator(pg, btn, require_hit=True)
    print("clicked at", pt)
except Exception as e:
    print("CLICK ERR:", repr(e)[:200])

time.sleep(4)
print("DOM isTrusted events:", f.evaluate("()=>window.__ev"))
print("RESPONSES:", json.dumps(responses, ensure_ascii=False)[:2000])

# 弹窗 frame 状态
for fr in pg.frames:
    if "selectjg" in fr.url:
        try:
            body = fr.evaluate("()=>document.body?document.body.innerText:''")
            print("DIALOG FRAME:", fr.url[:150], "body_len:", len(body),
                  "tree:", fr.locator("#manager-tree").count(),
                  "boxes:", fr.locator("div[id^=itocheckbox]").count(),
                  "body_head:", body[:120])
        except Exception as e:
            print("DIALOG FRAME err:", repr(e)[:100], fr.url[:120])

pg.screenshot(path=str(ROOT / "debug" / "diag_out" / "xm_live.png"), full_page=True, timeout=8000)
print("saved xm_live.png")

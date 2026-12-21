# -*- coding: utf-8 -*-
"""最底层点击验证：CDP DOM.getBoxModel 定位 + Input.dispatchMouseEvent 派发原生事件。
用无害的“查询”按钮做 A/B，不跑流程、不点新建。
"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)

def mf():
    for _ in range(20):
        f = next((x for x in pg.frames if x.name == "mainframe"), None)
        if f:
            try:
                if f.locator("#cname").count() > 0:
                    return f
            except Exception:
                pass
        time.sleep(0.4)
    return None

f = mf()
if not f:
    print("NO MAINFRAME"); sys.exit(2)
print("mainframe OK")

caps = []
def on_resp(r):
    if "hzpjytopinfo" in r.url:
        caps.append((r.status, r.url.split("?")[0]))
pg.on("response", on_resp)

# 用 CDP 拿 frame 的 DOM 盒子模型，得到查询按钮的顶层视口坐标
def dom_point(selector: str):
    """DOM.getBoxModel via execution context -> top-level viewport center."""
    rect = f.evaluate("""(sel)=>{
      const el=document.querySelector(sel); if(!el)return null;
      const r=el.getBoundingClientRect();
      const fr=document.getElementById('mainframe'); // 在 frame 内为空
      return {x:r.x,y:r.y,w:r.width,h:r.height};
    }""", selector)
    if not rect:
        return None
    off = pg.evaluate("""()=>{const r=document.getElementById('mainframe').getBoundingClientRect();
      return {x:r.x,y:r.y};}""")
    return off["x"] + rect["x"] + rect["w"]/2, off["y"] + rect["y"] + rect["h"]/2

pt = dom_point("#search")
print("查询按钮 顶层视口坐标:", pt)
if not pt:
    print("NO POINT"); sys.exit(2)
x, y = pt

# CDP session 直接派发原生输入事件
cdp = ctx.new_cdp_session(pg)
print("CDP session OK")

def dispatch(t, **kw):
    p = {"type": t, "x": x, "y": y}
    p.update(kw)
    cdp.send("Input.dispatchMouseEvent", p)

print(">>> 方案 B: CDP Input.dispatchMouseEvent (最底层原生输入)")
# 真人式轨迹
dispatch("mouseMoved", x=x-260, y=y-120)
time.sleep(0.1)
for i in range(1, 13):
    dispatch("mouseMoved", x=x-260 + (260)*i/12, y=y-120 + (120)*i/12)
    time.sleep(0.03)
dispatch("mouseMoved", x=x, y=y)
time.sleep(0.6)
print("hover:", f.evaluate("()=>document.querySelector('#search').matches(':hover')"))
dispatch("mousePressed", button="left", buttons=1, clickCount=1)
time.sleep(0.12)
dispatch("mouseReleased", button="left", buttons=0, clickCount=1)
print("dispatched mousePressed/Released")

time.sleep(3)
print("=== 查询请求 ===", caps)
print("RESULT:", "TRIGGERED" if caps else "NOT TRIGGERED")

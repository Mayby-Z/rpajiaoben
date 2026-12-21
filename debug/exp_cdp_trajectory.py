# -*- coding: utf-8 -*-
"""实验：CDP 真人式鼠标轨迹（多步移动+hover停留+点击）能否绕过 400。"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page

ROOT=Path(__file__).resolve().parent.parent
site=SiteConfig.load(ROOT/"config"/"jyxt_preset.json")
_,b,ctx=get_browser_session(site,ensure_cdp_browser(site),log=lambda m:print("[LOG]",m))
pg=select_existing_page(ctx,site)
def mf():
    for _ in range(20):
        f=next((x for x in pg.frames if x.name=="mainframe"),None)
        if f:
            try:
                if f.locator("#cname").count()>0:return f
            except Exception:pass
        time.sleep(0.4)
    return None
f=mf()
if not f: print("NO MF");sys.exit(2)
f.locator("#cname").fill("精华霜"); f.locator("#search").click(); time.sleep(2)

target=f.locator(site.selectors["new_button"]).first
target.scroll_into_view_if_needed(timeout=8000)
time.sleep(0.3)
rect=target.evaluate("e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height};}")
off=pg.evaluate("()=>{const r=document.getElementById('mainframe').getBoundingClientRect();return {x:r.x,y:r.y};}")
vx=off["x"]+rect["x"]+rect["w"]/2; vy=off["y"]+rect["y"]+rect["h"]/2
print("target viewport:",(vx,vy))

caps=[]
pg.on("response",lambda r: caps.append((r.status,r.url.split('?')[0])) if "task.do" in r.url else None)

# 真人式：先移动到远处，分多步滑到按钮，hover 停留，再按下/松开
pg.mouse.move(vx-350, vy-140, steps=1)
time.sleep(0.2)
pg.mouse.move(vx, vy, steps=25)
time.sleep(0.9)  # hover 停留
print("hover check:", target.evaluate("e=>e.matches(':hover')"))
pg.mouse.down()
time.sleep(0.12)
pg.mouse.up()
print("CDP trajectory click done")
for i in range(16):
    time.sleep(0.5)
    if caps: break
print("CAPS:",caps)
print("page:",pg.url[:100])
print("all pages:",[p.url[:90] for c in b.contexts for p in c.pages])
print("frames:",[(fr.name,fr.url[:70]) for fr in pg.frames])
for fr in pg.frames:
    try:
        if fr.locator("form#djForm").count()>0: print("FORM FOUND",fr.name)
    except Exception:pass
# 检查是否弹了确认框
try:
    dlg = pg.evaluate("""()=>{
      const els=Array.from(document.querySelectorAll('div,span'));
      const hit=els.find(e=>e.children.length===0 && /您确定要【检验申请】吗/.test(e.textContent||''));
      return hit?hit.parentElement.outerHTML.slice(0,400):null;
    }""")
    print("confirm dialog top:",dlg)
except Exception as e: print("dlg err",repr(e)[:60])
try:
    dlg2=f.evaluate("""()=>{
      const els=Array.from(document.querySelectorAll('div,span'));
      const hit=els.find(e=>/您确定要【检验申请】吗/.test(e.textContent||'')&&e.children.length<3);
      return hit?hit.parentElement.outerHTML.slice(0,400):null;
    }""")
    print("confirm dialog frame:",dlg2)
except Exception as e: print("dlg2 err",repr(e)[:60])
pg.screenshot(path=str(ROOT/"debug"/"diag_out"/"traj_click.png"),full_page=True,timeout=5000)
print("screenshot saved")

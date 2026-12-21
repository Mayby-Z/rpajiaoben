# -*- coding: utf-8 -*-
"""对比不同点击方式打开检验类型弹窗：DOM click vs CDP 点击。当前申请表已打开。"""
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
pg = next((p for c in b.contexts for p in c.pages if "create_process" in p.url), None)
if not pg: print("NO FORM"); sys.exit(2)
f = next((x for x in pg.frames if x.name == "" and "create_process" in x.url), pg.main_frame)

def dialog_state():
    d = next((x for x in pg.frames if x.name == "winbox_frame"), None)
    if not d: return {"frame": False}
    return {
        "frame": True,
        "url": d.url[:180],
        "bodylen": len(d.evaluate("()=>document.body?document.body.innerText:''")),
        "tree": d.locator("#manager-tree").count(),
        "boxes": d.locator("div[id^=itocheckbox]").count(),
    }

def close_dialog():
    try:
        pg.evaluate("()=>{try{parent.jQuery.colorbox.close()}catch(e){}try{jQuery.colorbox.close()}catch(e){}}")
    except Exception:
        pass
    try:
        f.evaluate("()=>{try{jQuery.colorbox.close()}catch(e){}}")
    except Exception:
        pass
    time.sleep(0.5)

caps = []
pg.on("response", lambda r: caps.append((r.status, r.url[:160])) if "selectjg_xm" in r.url else None)

btn = f.locator("#addJYJX_00000001").first
print("=== 方式1: DOM element.click() ===")
close_dialog()
btn.evaluate("e=>e.click()")
time.sleep(3)
print("state:", json.dumps(dialog_state(), ensure_ascii=False))
print("caps:", caps[-3:])

print("=== 方式2: 派发 jQuery trigger('click') ===")
close_dialog()
f.evaluate("()=>jQuery('#addJYJX_00000001').trigger('click')")
time.sleep(3)
print("state:", json.dumps(dialog_state(), ensure_ascii=False))
print("caps:", caps[-3:])

print("=== 方式3: CDP 原生点击 ===")
close_dialog()
realmouse.cdp_click_locator(pg, btn)
time.sleep(3)
print("state:", json.dumps(dialog_state(), ensure_ascii=False))
print("caps:", caps[-3:])

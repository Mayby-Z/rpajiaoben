# -*- coding: utf-8 -*-
"""检查检验项目弹窗 iframe 内容，定位 tree 节点未渲染的原因。"""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session

site = SiteConfig.load(Path(__file__).resolve().parent.parent / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: None)
pages = [p for c in b.contexts for p in c.pages]
pg = next((p for p in pages if "create_process" in p.url), None)
if not pg:
    print("NO create_process page"); sys.exit(2)
print("PAGE:", pg.url[:120])
print("MAIN body head:", repr(pg.evaluate("()=>document.body.innerText.slice(0,250)")))
print("MAIN values:", json.dumps(pg.evaluate("""()=>{const o={};for(const id of ['cname','norm','amount','checked_item','mycombox','product_type','product_type_child']){const e=document.getElementById(id);if(e)o[id]=(e.value||'').slice(0,60);}return o;}"""), ensure_ascii=False))

f = next((f for f in pg.frames if f.name == "winbox_frame"), None)
print("DIALOG:", f.url[:160] if f else None)
if f:
    body = f.evaluate("()=>document.body?document.body.innerText:''")
    print("DIALOG bodylen:", len(body))
    print("DIALOG body:", repr(body[:600]))
    print("div[id^=itocheckbox]:", f.locator("div[id^=itocheckbox]").count())
    print("#manager-tree:", f.locator("#manager-tree").count())
    ids = f.evaluate("""()=>Array.from(document.querySelectorAll('[id]')).map(e=>e.id).filter(i=>/tree|check|item|xm/i.test(i)).slice(0,40)""")
    print("tree-ish ids:", json.dumps(ids, ensure_ascii=False))
    print("HTML head:", f.evaluate("()=>document.documentElement.outerHTML.slice(0,700)"))
    print("scripts:", json.dumps(f.evaluate("""()=>Array.from(document.scripts).map(s=>s.src).filter(Boolean).slice(0,15)"""), ensure_ascii=False))

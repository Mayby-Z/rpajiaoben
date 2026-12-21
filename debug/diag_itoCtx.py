# -*- coding: utf-8 -*-
"""在压缩的 apply.js 里定位 itoShowBox/selectjg_xm 调用上下文。"""
import sys, json, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = next((p for c in b.contexts for p in c.pages if "create_process" in p.url), None)
if not pg: print("NO FORM"); sys.exit(2)
f = next((x for x in pg.frames if x.locator("#addJYJX_00000001").count() > 0), pg.main_frame)
scripts = f.evaluate("""()=>Array.from(document.scripts).map(s=>s.src).filter(s=>s.indexOf('hzp_jy_apply')>=0)""")
src = pg.evaluate("""async (u)=>{const r=await fetch(u);return await r.text()}""", scripts[0])

for keyword in ["selectjg_xm", "itoShowBox", "addJYJX", "getAllJYXM"]:
    print(f"\n===== {keyword} =====")
    for m in list(re.finditer(re.escape(keyword), src))[:5]:
        s = max(0, m.start()-350); e = min(len(src), m.end()+350)
        print(src[s:e].replace("\r"," ")[:750])
        print("---")

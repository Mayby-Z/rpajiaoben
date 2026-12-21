# -*- coding: utf-8 -*-
"""读 itoShowBox 的调用点源码(hzp_jy_apply.js 138行附近) + 页面可能的 token 变量。"""
import sys, json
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

# 用 CDP 拿 hzp_jy_apply.js 完整源码片段
scripts = f.evaluate("""()=>Array.from(document.scripts).map(s=>s.src).filter(s=>s.indexOf('hzp_jy_apply')>=0)""")
print("SCRIPTS:", scripts)
src = pg.evaluate("""async (u)=>{try{const r=await fetch(u);return await r.text()}catch(e){return 'ERR '+e}}""", scripts[0] if scripts else "")
lines = src.split("\n")
print("TOTAL LINES:", len(lines))
# 打印 120-160 行
for i in range(max(0,120), min(len(lines),165)):
    print(f"{i+1}: {lines[i][:300]}")

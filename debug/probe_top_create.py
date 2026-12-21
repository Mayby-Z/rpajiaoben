# -*- coding: utf-8 -*-
"""读顶层 top.createProcess 实现 + cp_tokenkey 生成/刷新逻辑。"""
import sys, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)

# 顶层 createProcess
top_src = pg.evaluate("""() => {
  const out={};
  try { out.topCreateProcess = String(window.top.createProcess).slice(0,4000); } catch(e){ out.err=String(e); }
  return out;
}""")
print("=== top.createProcess ===")
print(top_src.get("topCreateProcess", top_src))

# 顶层脚本里 createProcess / cp_tokenkey 定义
hits = pg.evaluate("""async () => {
  const out=[]; const re=/function createProcess|createProcess\\s*=|cp_tokenkey|create_process/;
  for (const s of Array.from(document.scripts)) {
    let t='';
    if (s.src) { try { t=await fetch(new URL(s.src,location.href),{signal:AbortSignal.timeout(6000)}).then(r=>r.text()); } catch(e){ continue; } }
    else t=s.textContent||'';
    if (re.test(t)) {
      let i=t.search(re); if(i<0)i=0;
      out.push({src:s.src||'(inline)', snippet:t.slice(Math.max(0,i-300), i+2200)});
      if(out.length>=10) break;
    }
  }
  return out;
}""")
print("\n=== TOP SCRIPT HITS ===")
for h in hits:
    print("\nSRC:", h["src"][:130]); print(h["snippet"][:2400])

(ROOT/"debug"/"diag_out"/"top_create.json").write_text(
    json.dumps({"top": top_src, "scripts": hits}, ensure_ascii=False, indent=2), encoding="utf-8")
print("\nsaved top_create.json")

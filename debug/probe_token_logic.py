# -*- coding: utf-8 -*-
"""读取 createProcess / cp_tokenkey 生成逻辑，判断 400 根因（令牌时效/绑定）。"""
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

def get_mainf():
    for _ in range(30):
        f = next((x for x in pg.frames if x.name == "mainframe"), None)
        if f and "Applylist" in (f.url or ""):
            return f
        time.sleep(0.3)
    return None

mainf = get_mainf()
if not mainf:
    # 恢复
    pg.goto(site.start_url, wait_until="domcontentloaded", timeout=20000)
    mainf = get_mainf()
print("mainf:", mainf.url[:100] if mainf else None)

# createProcess 函数源码
src = mainf.evaluate("""() => {
  const out = {};
  try { out.createProcess = String(window.createProcess).slice(0, 2000); } catch(e) { out.createProcess='ERR '+e; }
  try { out.tokenkeyGlobal = String(window.cp_tokenkey); } catch(e) {}
  // 找所有含 cp_tokenkey 的隐藏 input
  out.tokenInputs = Array.from(document.querySelectorAll('input')).filter(i=>/token/i.test(i.id+i.name)).map(i=>({id:i.id,name:i.name,value:String(i.value).slice(0,80)}));
  // 找 createProcess 定义所在 script 片段
  return out;
}""")
print("\n=== createProcess / token globals ===")
print(json.dumps(src, ensure_ascii=False, indent=2)[:3000])

# 在所有脚本源码里搜 createProcess 与 cp_tokenkey 定义
hits = mainf.evaluate("""async () => {
  const out=[];
  const patterns=/createProcess|cp_tokenkey|task\\.do|create_process/;
  for (const s of Array.from(document.scripts)) {
    let t = s.src ? '' : (s.textContent||'');
    if (s.src) { try { t = await fetch(new URL(s.src, location.href),{signal:AbortSignal.timeout(5000)}).then(r=>r.text()); } catch(e){ continue; } }
    if (patterns.test(t)) {
      let i = t.search(/function createProcess|createProcess\\s*=|cp_tokenkey|create_process/);
      if (i<0) i=0;
      out.push({src:s.src||'(inline)', snippet:t.slice(Math.max(0,i-200), i+900)});
      if (out.length>=6) break;
    }
  }
  return out;
}""")
print("\n=== SCRIPT HITS ===")
for h in hits:
    print("\nSRC:", h["src"][:120])
    print(h["snippet"][:1100])

(ROOT / "debug" / "diag_out" / "token_logic.json").write_text(
    json.dumps({"globals": src, "scripts": hits}, ensure_ascii=False, indent=2), encoding="utf-8")
print("\nsaved token_logic.json")

# -*- coding: utf-8 -*-
"""遍历所有 frame，找 createProcess 定义与 cp_tokenkey 生成逻辑。"""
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

print("frames:", len(pg.frames))
all_hits = []
for idx, f in enumerate(pg.frames):
    print(f"\n--- FRAME[{idx}] name={f.name!r} url={f.url[:90]}")
    try:
        info = f.evaluate("""async () => {
          const o = {hasCreate: typeof window.createProcess, url: location.href};
          try { o.createSrc = String(window.createProcess).slice(0,1500); } catch(e){}
          const re=/cp_tokenkey|function createProcess|create_process|tokenkey/;
          const hits=[];
          for (const s of Array.from(document.scripts)) {
            let t='';
            if (s.src) { try { t=await fetch(new URL(s.src,location.href),{signal:AbortSignal.timeout(5000)}).then(r=>r.text()); } catch(e){ continue; } }
            else t=s.textContent||'';
            if (re.test(t)) {
              const m=t.match(re); let i=t.search(re); if(i<0)i=0;
              hits.push({src:s.src||'(inline)', snippet:t.slice(Math.max(0,i-200),i+900)});
            }
          }
          o.hits=hits.slice(0,8);
          return o;
        }""")
        print("  hasCreate:", info.get("hasCreate"))
        if info.get("createSrc"):
            print("  createSrc:", info["createSrc"][:800].replace("\n", " "))
        for h in info.get("hits", []):
            print("  HIT", h["src"][:100]); print("   ", h["snippet"][:800].replace("\n", " "))
        all_hits.append({"frame": idx, "name": f.name, "url": f.url, "info": info})
    except Exception as e:
        print("  eval err:", repr(e)[:90])

(ROOT/"debug"/"diag_out"/"token_source.json").write_text(
    json.dumps(all_hits, ensure_ascii=False, indent=2), encoding="utf-8")
print("\nsaved token_source.json")

# -*- coding: utf-8 -*-
"""一次性综合诊断：稳健恢复列表页 -> 读 createProcess 源码 -> 查询 -> 新建 -> 抓响应。"""
import sys, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "debug" / "diag_out"
OUT.mkdir(parents=True, exist_ok=True)
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)

def eval_safe(frame, js, retry=3):
    for _ in range(retry):
        try:
            return frame.evaluate(js)
        except Exception as e:
            err = str(e)[:60]
            time.sleep(0.4)
    return "EVAL_ERR " + err

def get_mainf_ready():
    """只等待当前页面 mainframe 就绪，不再自动 goto（避免打坏会话）。"""
    for attempt in range(20):
        f = next((x for x in pg.frames if x.name == "mainframe"), None)
        if f:
            try:
                if f.locator("#cname").count() > 0:
                    return f
            except Exception:
                pass
        time.sleep(0.5)
    return None

mainf = get_mainf_ready()
print("mainf:", mainf.url[:100] if mainf else None)
if not mainf:
    print("NO MAINFRAME, abort"); sys.exit(2)

# 1) createProcess 源码 + cp_tokenkey 来源
src = eval_safe(mainf, """() => {
  const out = {};
  try { out.createProcess = String(window.createProcess).slice(0, 2500); } catch(e) { out.createProcess='ERR '+e; }
  out.tokenInputs = Array.from(document.querySelectorAll('input')).filter(i=>/token/i.test(i.id+' '+i.name)).map(i=>({id:i.id,name:i.name,value:String(i.value).slice(0,90)}));
  out.hasJQ = typeof window.jQuery !== 'undefined';
  return out;
}""")
print("\n=== createProcess SOURCE ===")
print(str(src)[:2800])

# 2) 脚本里 createProcess / cp_tokenkey 定义
hits = eval_safe(mainf, """async () => {
  const out=[]; const re=/createProcess|cp_tokenkey|create_process/;
  for (const s of Array.from(document.scripts)) {
    let t='';
    if (s.src) { try { t=await fetch(new URL(s.src,location.href),{signal:AbortSignal.timeout(5000)}).then(r=>r.text()); } catch(e){ continue; } }
    else t=s.textContent||'';
    if (re.test(t)) {
      let i=t.search(/function createProcess|createProcess\\s*=|cp_tokenkey|create_process/i); if(i<0)i=0;
      out.push({src:s.src||'(inline)', snippet:t.slice(Math.max(0,i-150), i+1100)});
      if(out.length>=8) break;
    }
  }
  return out;
}""")
print("\n=== SCRIPT HITS ===")
if isinstance(hits, list):
    for h in hits:
        print("\nSRC:", h["src"][:110]); print(h["snippet"][:1200])
else:
    print(hits)

# 3) 查询 -> 读 token -> 新建 -> 抓响应
caps = []
pg.on("response", lambda r: caps.append({"status": r.status, "url": r.url[:160],
       "post": (r.request.post_data or "")[:260] if ".do" in r.url else ""}) if ".do" in r.url else None)
try:
    mainf.locator("#cname").fill("精华霜")
    mainf.locator("#search").click(timeout=10000)
    time.sleep(2)
except Exception as e:
    print("search err:", repr(e)[:100])

token_before = eval_safe(mainf, """() => {
  const i=Array.from(document.querySelectorAll('input')).find(x=>/token/i.test(x.id+' '+x.name));
  return i?String(i.value).slice(0,90):null;
}""")
print("\ntoken before click:", token_before)

try:
    mainf.locator(site.selectors["new_button"]).first.click(timeout=10000)
    time.sleep(3)
except Exception as e:
    print("click err:", repr(e)[:100])
print("\n=== RESPONSES ===")
print(json.dumps(caps, ensure_ascii=False, indent=2)[:3000])

(OUT / "root_cause.json").write_text(
    json.dumps({"create": src, "scripts": hits, "token_before": token_before, "responses": caps},
               ensure_ascii=False, indent=2), encoding="utf-8")
print("\nsaved root_cause.json")

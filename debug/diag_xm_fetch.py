# -*- coding: utf-8 -*-
"""聚焦测试：在申请表页面上下文用 fetch 请求 iframe 同款 URL，看状态码/响应体。"""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = None
for c in b.contexts:
    for p in c.pages:
        try:
            if p.locator("form#djForm").count() > 0: pg = p; break
        except Exception: pass
    if pg: break
if not pg: print("NO FORM"); sys.exit(2)
f = next((x for x in pg.frames if x.locator("#addJYJX_00000001").count() > 0), pg.main_frame)

u = "/jyxt/itownet/hzp_jy/selectjg_xm_jyjg_find.jsp?type=1&dataid=&elementId=addJYJX_00000001"
res = f.evaluate("""async (u) => {
  const out = {};
  const variants = [
    ['plain', u, {}],
    ['xhr', u, {'X-Requested-With':'XMLHttpRequest'}],
    ['ajax_cachebust', u+'&_='+Date.now(), {'X-Requested-With':'XMLHttpRequest'}],
  ];
  for (const [name, url, hdrs] of variants) {
    const ctl = new AbortController();
    const t = setTimeout(()=>ctl.abort(), 12000);
    try {
      const r = await fetch(url, {credentials:'same-origin', headers:hdrs, signal:ctl.signal});
      const txt = await r.text();
      out[name] = {status:r.status, len:txt.length, type:r.type, redirected:r.redirected,
                   head:txt.slice(0,200), boxes:(txt.match(/itocheckbox/g)||[]).length};
    } catch(e) { out[name] = {err:String(e).slice(0,150)}; }
    clearTimeout(t);
  }
  return out;
}""", u)
print(json.dumps(res, ensure_ascii=False, indent=2)[:5000])

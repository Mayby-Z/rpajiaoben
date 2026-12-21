# -*- coding: utf-8 -*-
"""让真实浏览器重新加载站点首页，执行瑞数JS挑战拿到动态cookie，验证是否恢复 200。"""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))

pg = next((p for c in b.contexts for p in c.pages if "jyxt.nmpa.gov.cn" in p.url), None)
if not pg:
    pg = ctx.new_page()

def waf():
    return {c["name"]: str(c["value"])[:22] for c in ctx.cookies()
            if c["name"] in ("acw_tc","NfBCSins2OywO","NfBCSins2OywP","JSESSIONID") and "jyxt" in c.get("domain","")}

print("BEFORE:", json.dumps(waf()))

# 重新导航到首页，触发瑞数挑战（真实浏览器会执行JS）
print(">>> 导航到首页执行瑞数挑战")
pg.goto("https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp",
        wait_until="domcontentloaded", timeout=30000)
time.sleep(6)
print("URL after:", pg.url[:120])
print("AFTER:", json.dumps(waf()))

# 检查页面是否正常（有 #cname 说明放行）
try:
    cname = pg.locator("#cname").count()
    frames_ok = [fr.name for fr in pg.frames][:10]
    print("cname count:", cname, "frames:", frames_ok)
except Exception as e:
    print("check err", repr(e)[:100])

# 低风险：请求一次 apply.js 静态资源验证是否放行
try:
    res = pg.evaluate("""async ()=>{
      const r=await fetch('/jyxt/itownet/_static/js/_form/hzp_jy_apply.js?v=1',{credentials:'same-origin'});
      return {status:r.status,len:(await r.text()).length};}""")
    print("JS PROBE:", json.dumps(res))
except Exception as e:
    print("probe err", repr(e)[:100])

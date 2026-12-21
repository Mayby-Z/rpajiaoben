# -*- coding: utf-8 -*-
"""单次连接：重载首页让瑞数挑战通过 -> 验证放行 -> 保持页面。不跑业务请求。"""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import SiteConfig
from src.browser import ensure_cdp_browser
from src.automator import get_browser_session, select_existing_page

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")
_, b, ctx = get_browser_session(site, ensure_cdp_browser(site), log=lambda m: print("[LOG]", m))
pg = select_existing_page(ctx, site)
print("PAGE:", pg.url[:110])

start = site.start_url
for attempt in (1,2,3):
    print(f">>> 第 {attempt} 次载入起始页")
    pg.goto(start, wait_until="domcontentloaded", timeout=40000)
    # 瑞数 JS 挑战执行窗口
    for wait in (3,3,3):
        pg.wait_for_timeout(wait*1000)
        try:
            probe = pg.evaluate("""async ()=>{
              const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
              if(!s)return {status:-1,len:0};
              const r=await fetch(s.src,{credentials:'same-origin'});
              return {status:r.status,len:(await r.text()).length};}""")
        except Exception as e:
            probe = {"err":str(e)[:80]}
        print(f"  probe: {json.dumps(probe)}")
        if probe.get("status")==200:
            print("WAF PASSED -> 页面已放行")
            sys.exit(0)
print("WAF STILL BLOCKED")
sys.exit(1)

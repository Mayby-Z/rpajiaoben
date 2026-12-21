# -*- coding: utf-8 -*-
import time
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
mainf = next((f for f in pg.frames if f.name == "mainframe"), None)

# 监听 create_process 的请求与响应
cap = {"req": None, "resp": None}
def on_req(r):
    if "create_process" in r.url:
        cap["req"] = {"method": r.method, "post": r.post_data, "headers": dict(r.headers)}
pg.on("request", on_req)
def on_resp(r):
    if "create_process" in r.url:
        cap["resp"] = {"status": r.status, "headers": dict(r.headers)}
pg.on("response", on_resp)

# 先点查询（不触发流程），看一次正常 ajax 的请求头作为对照
if mainf:
    mainf.locator("#search").click()
    time.sleep(2)

# 读取顶层 token 当前值
token = pg.evaluate("()=>document.getElementById('cp_tokenkey').value")
print("token:", token)

# 直接在页面内用表单同样字段发 fetch，对比普通表单提交与手动 POST
test = pg.evaluate(
    """async () => {
      const body = new URLSearchParams();
      body.set('cp_tokenkey', document.getElementById('cp_tokenkey').value);
      body.set('pdefid', 'y-hp3bxqus-gs');
      body.set('cp_username', document.getElementById('cp_username').value);
      body.set('cp_place', 'true');
      body.set('jy_apply_type', 'undefined');
      const r = await fetch('https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/task.do?method=create_process', {
        method:'POST', headers:{'Content-Type':'application/x-www-form-urlencoded'},
        body: body.toString(), credentials:'include'
      });
      const t = await r.text();
      return {status:r.status, len:t.length, head:t.slice(0,200)};
    }"""
)
print("\nmanual fetch create_process:", test)
print("\n captured form req:", cap["req"])
print(" captured resp:", cap["resp"])
pw.stop()

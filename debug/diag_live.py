# -*- coding: utf-8 -*-
"""诊断：复用当前 Chrome -> 走流程 -> 抓所有 .do/.jsp 请求状态码，定位拦截点。

走的是与主程序完全相同的连接路径（ensure_cdp_browser / get_browser_session），
不会硬编码 http://127.0.0.1:9222（新版 Chrome 内置调试该地址返回 404）。
只读为主：会点“查询”和“新建申请”，但不填表、不提交。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.automator import get_browser_session, select_existing_page
from src.browser import ensure_cdp_browser
from src.config import SiteConfig

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "debug" / "diag_out"
OUT.mkdir(parents=True, exist_ok=True)

site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")


def log(msg: str) -> None:
    print(msg, flush=True)


log("1) 解析 CDP 端点…")
session = ensure_cdp_browser(site)
log(f"   endpoint = {session.get('endpoint')}")
log(f"   attach_mode = {session.get('attach_mode', session.get('detection', {}).get('method'))}")

log("2) 连接浏览器（若弹出授权窗，请点“允许”）…")
_, _, context = get_browser_session(site, session, log=log)
page = select_existing_page(context, site)
log(f"   page = {page.url}")

captured: list[dict] = []


def on_response(resp) -> None:
    url = resp.url
    if ".do" in url or ".jsp" in url:
        item = {"status": resp.status, "url": url.split("?")[0], "full": url[:200]}
        try:
            if resp.status >= 400 or "menu.do" in url:
                item["body"] = resp.text()[:400]
        except Exception as exc:
            item["body_err"] = str(exc)[:80]
        captured.append(item)
        log(f"   RESP {resp.status} {url.split('?')[0]}")


def on_failed(req) -> None:
    captured.append({"status": "FAILED", "url": req.url.split("?")[0], "err": str(req.failure)[:120]})
    log(f"   FAILED {req.url.split('?')[0]}")


page.on("response", on_response)
page.on("requestfailed", on_failed)

log("3) 找 mainframe…")
mainf = None
for _ in range(20):
    mainf = next((f for f in page.frames if f.name == "mainframe"), None)
    if mainf:
        break
    time.sleep(0.4)
if not mainf:
    log("   !! 未找到 mainframe，打印当前 frames：")
    for f in page.frames:
        log(f"      name={f.name!r} url={f.url[:100]}")
    page.screenshot(path=str(OUT / "no_mainframe.png"), full_page=True, timeout=5000)
    (OUT / "report.json").write_text(json.dumps(captured, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.exit(2)
log(f"   mainframe = {mainf.url[:120]}")

log("4) 点查询…")
try:
    mainf.locator(site.selectors["search_input"]).fill("精华霜")
    mainf.locator(site.selectors["search_button"]).click(timeout=10000)
    time.sleep(2.5)
except Exception as exc:
    log(f"   查询失败: {exc!r}")
page.screenshot(path=str(OUT / "01_after_search.png"), full_page=True, timeout=5000)

log("5) 点“化妆品检验申请”新建…")
try:
    mainf.locator(site.selectors["new_button"]).first.click(timeout=10000)
    time.sleep(3)
except Exception as exc:
    log(f"   新建点击失败: {exc!r}")

log("6) 枚举页面/frame，找 form#djForm…")
found_form = False
for f in page.frames:
    try:
        cnt = f.locator("form#djForm").count()
        if cnt:
            found_form = True
            log(f"   找到申请表: frame name={f.name!r} url={f.url[:100]}")
    except Exception:
        pass
for idx, p in enumerate([p for c in page.context.browser.contexts for p in c.pages]):
    log(f"   PAGE[{idx}] {p.url[:110]} | {p.title()[:40]}")

page.screenshot(path=str(OUT / "02_after_new.png"), full_page=True, timeout=5000)

(OUT / "report.json").write_text(json.dumps(captured, ensure_ascii=False, indent=2), encoding="utf-8")
log(f"7) 完成。抓到 {len(captured)} 条请求。找到申请表 = {found_form}")
log(f"   报告: {OUT / 'report.json'}")
log(f"   截图: {OUT / '01_after_search.png'}, {OUT / '02_after_new.png'}")

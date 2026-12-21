# -*- coding: utf-8 -*-
"""只读验证：连接 CDP -> 复用/打开列表 -> 查询 -> 等待表格稳定。不新建、不填表、不提交。"""
from __future__ import annotations
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import SiteConfig
from src.models import Bill
from src.automator import WebAutomator, get_browser_session, select_existing_page
from src.browser import ensure_cdp_browser

ROOT = Path(__file__).resolve().parent.parent
site = SiteConfig.load(ROOT / "config" / "jyxt_preset.json")

bill = Bill(product_name="玫瑰")  # 仅用于查询关键字，不填表

auto = WebAutomator(site, bill, ROOT / "screenshots" / "debug", ROOT / "dist" / "debug", slow_mo=120, timeout=15000)

logs = []
def log(m):
    logs.append(m)
    print("[LOG]", m)

session = ensure_cdp_browser(site)
_, _, context = get_browser_session(site, session, log=log)
page = select_existing_page(context, site)
print("PAGE:", page.url)

auto._open_start_page(page, log)
print("after open url:", page.url)

# 查询
auto._set_value(page, site.selectors["search_input"], bill.product_name, "查询框", "search_input")
auto._click(page, site.selectors["search_button"], "查询", "search_button")
auto._wait_table_loading(page, bill.product_name)
print("table settled OK")

# 读取总数与行
mainf = None
for f in page.frames:
    if f.name == "mainframe":
        mainf = f
if mainf:
    total = mainf.locator("#totalCount").text_content()
    rows = mainf.locator("#itoTablelist tr[height]").count()
    print("totalCount:", total, "dataRows:", rows)
print("LOGS:", logs)

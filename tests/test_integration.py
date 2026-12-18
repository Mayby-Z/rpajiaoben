"""Offline tests for config, Excel layer and local server."""

from __future__ import annotations

import tempfile
import unittest
import urllib.request
from pathlib import Path
from urllib.parse import quote

from src.browser import (
    find_chromium_executable,
    normalize_cdp_endpoint,
    parse_devtools_active_port,
)
from src.config import SiteConfig, build_field_values
from src.excel_loader import load_tasks
from src.sample_data import create_sample_workbook
from src.server import start_local_server


class IntegrationTests(unittest.TestCase):
    def test_local_config_loads(self) -> None:
        path = Path(__file__).resolve().parent.parent / "config" / "local_demo.json"
        config = SiteConfig.load(path)
        self.assertEqual(config.name, "本地演示站点")
        self.assertEqual(config.expected_host, "127.0.0.1")
        self.assertTrue(config.selectors["product_name"])

    def test_excel_to_bill_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            excel = create_sample_workbook(Path(temp) / "模拟数据.xlsx")
            tasks = load_tasks(excel)
            self.assertGreaterEqual(len(tasks), 1)
            values = build_field_values(tasks[0].bill)
            self.assertEqual(values["product_name"], "示例产品A")
            self.assertEqual(values["product_spec"], "50ml/瓶")
            self.assertIn("汞", values["test_requirement"])

    def test_cdp_endpoint_normalization(self) -> None:
        self.assertEqual(normalize_cdp_endpoint("http://127.0.0.1:9222/list.html"), "http://127.0.0.1:9222")
        self.assertEqual(normalize_cdp_endpoint("127.0.0.1:9223"), "http://127.0.0.1:9223")
        self.assertEqual(normalize_cdp_endpoint(""), "")

    def test_devtools_active_port_parsing(self) -> None:
        port, path = parse_devtools_active_port("9222\n/devtools/browser/abc-123\n")
        self.assertEqual(port, 9222)
        self.assertEqual(path, "/devtools/browser/abc-123")

        port, path = parse_devtools_active_port("9333\nbrowser-target-id\n")
        self.assertEqual(port, 9333)
        self.assertEqual(path, "/devtools/browser/browser-target-id")

        with self.assertRaises(ValueError):
            parse_devtools_active_port("not-a-port")

    def test_jyxt_preset_config_loads(self) -> None:
        path = Path(__file__).resolve().parent.parent / "config" / "jyxt_preset.json"
        config = SiteConfig.load(path)
        self.assertEqual(config.name, "化妆品注册和备案检验信息管理系统")
        self.assertEqual(
            config.start_url,
            "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp",
        )
        self.assertEqual(config.expected_host, "jyxt.nmpa.gov.cn")
        self.assertEqual(config.iframe_marker, "")
        self.assertEqual(config.logged_in_selector, "")

    def test_live_attach_config_loads(self) -> None:
        path = Path(__file__).resolve().parent.parent / "config" / "local_demo.json"
        config = SiteConfig.load(path)
        self.assertEqual(config.browser_attach_mode, "live")
        self.assertEqual(config.browser_channel, "chrome")
        self.assertGreaterEqual(config.cdp_connect_timeout_ms, 30_000)

    def test_chromium_detection(self) -> None:
        path = find_chromium_executable()
        if path is not None:
            self.assertTrue(Path(path).is_file())

    def test_local_server_starts_and_exports_xlsx(self) -> None:
        webapp = Path(__file__).resolve().parent.parent / "webapp"
        server, thread, url = start_local_server(webapp)
        try:
            self.assertIn("127.0.0.1", url)
            self.assertTrue(thread.is_alive())
            response = urllib.request.urlopen(
                url + "/export.xlsx?data=" + quote('{"productName":"测试"}')
            )
            self.assertIn("spreadsheetml", response.headers.get("Content-Type", ""))
            self.assertTrue(response.read().startswith(b"PK"))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()

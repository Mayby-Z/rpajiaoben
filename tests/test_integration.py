"""Offline tests for config and Excel layer."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.config import SiteConfig, build_field_values
from src.excel_loader import load_tasks


class IntegrationTests(unittest.TestCase):
    def test_jyxt_preset_config_loads(self) -> None:
        path = Path(__file__).resolve().parent.parent / "config" / "jyxt_preset.json"
        config = SiteConfig.load(path)
        self.assertEqual(config.name, "国家药监局政务服务门户登录")
        self.assertEqual(
            config.start_url,
            "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp",
        )
        self.assertEqual(config.expected_host, "https://jyxt.nmpa.gov.cn")
        self.assertEqual(config.iframe_marker, "")
        self.assertEqual(config.logged_in_selector, "")

    def test_excel_loading(self) -> None:
        """Load tasks from the real data workbook."""
        path = Path(__file__).resolve().parent.parent / "data" / "药监委托单.xls"
        self.assertTrue(path.is_file())
        tasks = load_tasks(path)
        self.assertGreaterEqual(len(tasks), 1)
        values = build_field_values(tasks[0].bill)
        self.assertTrue(values["product_name"])
        self.assertIn("汞", values["test_requirement"])


if __name__ == "__main__":
    unittest.main()

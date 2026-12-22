"""Offline tests for the login-gate URL classification helpers."""

from __future__ import annotations

import unittest
from pathlib import Path

from src import browser, login_gate
from src.config import SiteConfig


class LoginGateTests(unittest.TestCase):
    def setUp(self) -> None:
        preset = Path(__file__).resolve().parent.parent / "config" / "jyxt_preset.json"
        self.site = SiteConfig.load(preset)

    def test_target_list_page_counts_as_logged_in(self) -> None:
        self.assertTrue(login_gate.is_logged_in_target(self.site.start_url, self.site))

    def test_portal_home_is_not_logged_in(self) -> None:
        url = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/main_index.jsp"
        self.assertFalse(login_gate.is_logged_in_target(url, self.site))

    def test_login_page_is_not_logged_in(self) -> None:
        url = ("https://zwfw.nmpa.gov.cn/web/user/login?backUrl="
               "https://zwfw.nmpa.gov.cn/web/ssologin/HZPZCBAJYXXGLXT")
        self.assertFalse(login_gate.is_logged_in_target(url, self.site))
        self.assertTrue(login_gate.is_login_page(url, self.site))

    def test_wrong_host_rejected_even_with_marker(self) -> None:
        url = "https://evil.example.com/a/hzpEnterpriseApplylist.jsp"
        self.assertFalse(login_gate.is_logged_in_target(url, self.site))

    def test_disabled_gate_short_circuits(self) -> None:
        self.site.login_gate_enabled = False
        self.assertEqual(login_gate.ensure_logged_in(self.site), {})

    def test_cached_endpoint_starts_empty(self) -> None:
        self.assertEqual(login_gate.cached_endpoint(), "")

    def test_ws_direct_passthrough(self) -> None:
        ws = "ws://127.0.0.1:9222/devtools/browser/abc-123"
        self.assertEqual(login_gate._resolve_launched_ws(ws, {}, None), ws)

    def test_empty_endpoint_resolves_to_empty(self) -> None:
        self.assertEqual(login_gate._resolve_launched_ws("", {}, None), "")

    def test_dead_port_does_not_return_fallback_ws(self) -> None:
        from unittest.mock import patch

        info = {"browser_id": "abc-123"}
        with (
            patch.object(login_gate, "_probe_cdp_ready", return_value=None),
            patch.object(login_gate, "_port_is_open", return_value=False),
            patch.object(login_gate.time, "sleep", lambda *_: None),
        ):
            # 等待窗口压到最小，避免单测耗时。
            result = login_gate._resolve_launched_ws(
                "http://127.0.0.1:9222", info, None, wait_s=0.01
            )
        self.assertEqual(result, "")


class SsoEntryClassificationTests(unittest.TestCase):
    def setUp(self) -> None:
        preset = Path(__file__).resolve().parent.parent / "config" / "jyxt_preset.json"
        self.site = SiteConfig.load(preset)

    def test_main_index_frame_counts_as_entered(self) -> None:
        # 旧 OpenWTSystem 口径：hostname 切到 jyxt 即成功（落地是 main_index 框架页）。
        url = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/_framework/main_index.jsp?log=first"
        self.assertTrue(login_gate.is_system_entered(url, self.site))
        self.assertTrue(login_gate.target_is_ready(url, self.site))

    def test_newlogin_page_is_not_entered(self) -> None:
        url = "https://jyxt.nmpa.gov.cn:9443/jyxt/newlogin.jsp"
        self.assertTrue(login_gate.is_jyxt_login_url(url, self.site))
        self.assertFalse(login_gate.is_system_entered(url, self.site))
        self.assertFalse(login_gate.target_is_ready(url, self.site))

    def test_zwfw_login_is_not_system_entered(self) -> None:
        url = "https://zwfw.nmpa.gov.cn/web/user/login"
        self.assertFalse(login_gate.is_system_entered(url, self.site))
        self.assertFalse(login_gate.target_is_ready(url, self.site))

    def test_apply_list_deep_link_is_ready(self) -> None:
        self.assertTrue(login_gate.target_is_ready(self.site.start_url, self.site))

    def test_auto_launch_only_accepts_google_chrome(self) -> None:
        # 本机同时开着 Edge 时，chrome 通道不得把 Edge 窗口当作可复用/启动目标。
        self.assertFalse(
            browser._window_matches_channel({"process": "msedge.exe", "pid": 1}, self.site)
        )
        self.assertTrue(
            browser._window_matches_channel({"process": "chrome.exe", "pid": 1}, self.site)
        )
        self.assertIsNone(
            browser._resolve_matched_executable({"process": "msedge.exe", "pid": 1}, self.site)
        )
        for name, path in browser.find_browser_candidates(self.site):
            self.assertEqual(name, "Google Chrome")
            self.assertTrue(path.lower().endswith("chrome.exe"))

    def test_legacy_menu_config_loaded(self) -> None:
        self.assertTrue(self.site.legacy_menu_flow)
        self.assertIn("HZPZCBAJYXXGLXT", self.site.sso_entry_url)
        self.assertEqual(self.site.menu_parent_text, "企业业务办理")
        self.assertEqual(self.site.menu_item_text, "化妆品检验")
        self.assertIn("show_menu_tree.jsp", self.site.menu_iframe_marker)
        self.assertEqual(self.site.main_ready_selector, "#cname")


if __name__ == "__main__":
    unittest.main()

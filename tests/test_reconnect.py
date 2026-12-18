"""Tests for long-lived browser session recovery helpers."""

from __future__ import annotations

import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import automator, browser
from src.automator import _page_match_score, is_recoverable_browser_error
from src.browser import read_live_browser_endpoint
from src.config import SiteConfig


class _FakePage:
    def __init__(self, url: str, title: str = "", closed: bool = False) -> None:
        self.url = url
        self._title = title
        self._closed = closed

    def is_closed(self) -> bool:
        return self._closed

    def title(self) -> str:
        return self._title


class _FakeBrowser:
    def __init__(self, probe_ok: bool) -> None:
        self.probe_ok = probe_ok
        self.contexts: list[object] = []

    def new_browser_cdp_session(self):
        if not self.probe_ok:
            raise RuntimeError("Target page, context or browser has been closed")
        return _FakeCdp()


class _FakeCdp:
    def send(self, method: str) -> dict:
        if method != "Browser.getVersion":
            raise AssertionError(method)
        return {"product": "Chrome/test"}

    def detach(self) -> None:
        return None


class ReconnectHelperTests(unittest.TestCase):
    def test_health_probe_requires_real_roundtrip(self) -> None:
        with patch.object(automator, "_BROWSER", _FakeBrowser(True)):
            self.assertTrue(automator._session_roundtrip_ok())
        with patch.object(automator, "_BROWSER", _FakeBrowser(False)):
            self.assertFalse(automator._session_roundtrip_ok())

    def test_reachable_debug_browser_reused_without_target_tab(self) -> None:
        site = SiteConfig(expected_host="127.0.0.1", start_url="http://127.0.0.1:8765/portal.html")
        with (
            patch.object(browser, "chrome_process_count", return_value=1),
            patch.object(browser, "chrome_window_titles", return_value=[]),
            patch.object(browser, "matched_browser_windows", return_value=[]),
            patch.object(browser, "_cdp_candidates", return_value=["http://127.0.0.1:9333"]),
            patch.object(browser, "_probe_cdp", return_value=None),
            patch.object(browser, "_is_real_browser", return_value=True),
            patch.object(browser, "_cdp_endpoint_identity", return_value="browser-uuid"),
        ):
            detection = browser.detect_existing_site(site)
        self.assertEqual(detection["method"], "cdp_reachable")
        self.assertEqual(detection["endpoint"], "http://127.0.0.1:9333")
        self.assertEqual(detection["browser_id"], "browser-uuid")

    def test_recoverable_error_classification(self) -> None:
        self.assertTrue(is_recoverable_browser_error("Target page, context or browser has been closed"))
        self.assertTrue(is_recoverable_browser_error(RuntimeError("Browser has been closed")))
        self.assertTrue(is_recoverable_browser_error("WebSocket is not open: ..."))
        self.assertFalse(is_recoverable_browser_error("当前主机名是 a，预期是 b"))
        self.assertFalse(is_recoverable_browser_error("找不到按钮：提交"))

    def test_page_scoring_prefers_host_and_start_url(self) -> None:
        site = SiteConfig(
            expected_host="zwfw.nmpa.gov.cn",
            start_url="https://zwfw.nmpa.gov.cn/web/user/login",
            expected_titles=["国家药监局政务服务门户登录"],
        )
        exact = _FakePage("https://zwfw.nmpa.gov.cn/web/user/login", "国家药监局政务服务门户登录")
        host_only = _FakePage("https://zwfw.nmpa.gov.cn/other", "其他页面")
        wrong_host_title = _FakePage("https://example.com/", "国家药监局政务服务门户登录")
        closed = _FakePage("https://zwfw.nmpa.gov.cn/web/user/login", "国家药监局政务服务门户登录", closed=True)
        internal = _FakePage("chrome://newtab/", "新标签页")

        self.assertGreater(_page_match_score(exact, site), _page_match_score(host_only, site))
        self.assertGreater(_page_match_score(host_only, site), _page_match_score(wrong_host_title, site))
        self.assertEqual(_page_match_score(closed, site), 0)
        self.assertEqual(_page_match_score(internal, site), 0)

    def test_debug_auth_prompt_title_detection(self) -> None:
        self.assertTrue(browser._is_debug_auth_prompt_title("要允许远程调试吗？"))
        self.assertTrue(browser._is_debug_auth_prompt_title("要允许远程调试吗?"))
        self.assertTrue(browser._is_debug_auth_prompt_title("Allow remote debugging?"))
        self.assertFalse(browser._is_debug_auth_prompt_title("国家药监局政务服务门户登录 - Google Chrome"))

    def test_auth_prompt_watcher_announces_prompt_and_close(self) -> None:
        import threading
        import time as _time

        logs: list[str] = []
        stop = threading.Event()
        prompt = {"hwnd": 123, "title": "要允许远程调试吗？"}
        sequence = [[prompt], [prompt], [], [], [prompt], [prompt]]
        index = {"value": 0}

        def fake_windows():
            current = sequence[min(index["value"], len(sequence) - 1)]
            index["value"] += 1
            if index["value"] >= len(sequence):
                stop.set()
            return current

        with (
            patch.object(automator, "debug_auth_prompt_windows", side_effect=fake_windows),
            patch.object(automator, "focus_debug_auth_prompt", return_value=prompt) as focus,
        ):
            worker = threading.Thread(
                target=automator._watch_live_auth_prompt,
                args=(stop, logs.append),
                daemon=True,
            )
            worker.start()
            worker.join(timeout=3)
            _time.sleep(0.05)
        self.assertGreaterEqual(focus.call_count, 1)
        joined = "\n".join(logs)
        self.assertIn("已检测到 Chrome 远程调试授权弹窗", joined)
        self.assertIn("已检测到 Chrome 授权弹窗关闭", joined)

    def test_live_endpoint_exposes_browser_identity(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        try:
            with tempfile.TemporaryDirectory() as temp:
                Path(temp, "DevToolsActivePort").write_text(
                    f"{port}\n/devtools/browser/test-browser-uuid\n",
                    encoding="utf-8",
                )
                site = SiteConfig(
                    browser_attach_mode="live",
                    browser_user_data_dir=temp,
                )
                info = read_live_browser_endpoint(site)
                self.assertEqual(
                    info["endpoint"],
                    f"ws://127.0.0.1:{port}/devtools/browser/test-browser-uuid",
                )
                self.assertEqual(info["browser_id"], "test-browser-uuid")
                self.assertTrue(info["detach_only"])
        finally:
            listener.close()


if __name__ == "__main__":
    unittest.main()
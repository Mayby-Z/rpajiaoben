"""Locate Chromium and detect an already-open configured site.

Detection is read-only and Windows-process oriented first: enumerate Chrome
processes and visible Chrome window titles, then probe local CDP endpoints.
Title/process matching is the lightweight, preferred route; CDP is only the
fallback when the matched browser does not expose a debugging endpoint.
"""

from __future__ import annotations

import ctypes
import json
import locale
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import winreg
from ctypes import wintypes
from pathlib import Path
from urllib.parse import urlparse

try:  # pywin32 ships in the runtime; keep the module importable without it.
    import win32process  # type: ignore
except Exception:  # pragma: no cover - fallback environment
    win32process = None

_RELATIVE_PATHS = (
    Path("chrome-win64") / "chrome.exe",
    Path("chrome-win") / "chrome.exe",
    Path("chrome-linux") / "chrome",
    Path("Chromium.app") / "Contents" / "MacOS" / "Chromium",
)

_BROWSER_PROCESS_NAMES = ("chrome.exe", "msedge.exe", "360se.exe", "360chrome.exe")
# (显示名, 进程名, 通道, 常见安装路径)
_BROWSER_PRIORITY = (
    ("Google Chrome", "chrome.exe", "chrome", [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]),
    ("Microsoft Edge", "msedge.exe", "msedge", [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]),
    ("360安全浏览器", "360se.exe", "360se", [
        r"C:\Program Files (x86)\360\360se6\Application\360se.exe",
        r"C:\Program Files\360\360se6\Application\360se.exe",
        r"C:\Program Files (x86)\360\360se9\Application\360se.exe",
        r"C:\Program Files\360\360se9\Application\360se.exe",
    ]),
    ("360极速浏览器", "360chrome.exe", "360chrome", [
        r"C:\Program Files (x86)\360\360Chrome\Chrome\Application\360chrome.exe",
        r"C:\Program Files\360\360Chrome\Chrome\Application\360chrome.exe",
    ]),
)
_CHANNEL_ALIASES = {
    "": "auto",
    "auto": "auto",
    "any": "auto",
    "chrome": "chrome",
    "google chrome": "chrome",
    "google-chrome": "chrome",
    "chrome-stable": "chrome",
    "msedge": "msedge",
    "edge": "msedge",
    "chromium": "chromium",
    "playwright": "chromium",
}
_CHANNEL_PROCESS_NAMES = {
    "chrome": ("chrome.exe",),
    "msedge": ("msedge.exe",),
    "360se": ("360se.exe",),
    "360chrome": ("360chrome.exe",),
}


def _site_channel(site: object | None) -> str:
    """规范化配置里的浏览器通道；未指定时默认按 Google Chrome 处理。"""
    if site is None:
        return "auto"
    raw = str(getattr(site, "browser_channel", "chrome") or "chrome").strip().lower()
    return _CHANNEL_ALIASES.get(raw, raw or "auto")


def _chrome_install_paths() -> list[str]:
    """Google Chrome 常见安装位置，含用户级 Bin 安装（中小企业常见）。"""
    local_appdata = os.environ.get("LOCALAPPDATA")
    paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    if local_appdata:
        root = Path(local_appdata) / "Google" / "Chrome"
        paths.extend(
            [
                str(root / "Application" / "chrome.exe"),
                str(root / "Bin" / "chrome.exe"),
                str(root / "Bin" / "chrome_proxy.exe"),
            ]
        )
    return paths


def _candidate_bases() -> list[Path]:
    bases: list[Path] = []
    env_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env_path and env_path != "0":
        bases.append(Path(env_path))
    if sys.platform == "win32":
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            bases.append(Path(local_appdata) / "ms-playwright")
    bases.append(Path.home() / ".cache" / "ms-playwright")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        bases.append(exe_dir / "ms-playwright")
        bases.append(exe_dir / ".local-browsers")
    return bases


def find_chromium_executable() -> str | None:
    for base in _candidate_bases():
        if not base.is_dir():
            continue
        for folder in sorted(base.glob("chromium-*"), reverse=True):
            for relative in _RELATIVE_PATHS:
                executable = folder / relative
                if executable.is_file():
                    return str(executable)
    return None


def _title_terms(site: object) -> list[str]:
    terms: list[str] = []
    expected_host = str(getattr(site, "expected_host", "") or "").strip()
    if expected_host:
        terms.append(expected_host)
    name = str(getattr(site, "name", "") or "").strip()
    if name:
        terms.append(name)
    titles = getattr(site, "expected_titles", None) or []
    terms.extend(str(title) for title in titles if title)
    return terms


def _tab_matches(target: dict[str, object], site: object) -> bool:
    url = str(target.get("url", ""))
    host = urlparse(url).hostname or ""
    expected_host = str(getattr(site, "expected_host", "") or "").strip()
    terms = _title_terms(site)
    if expected_host and host == expected_host:
        return True
    title = str(target.get("title", ""))
    return any(term and term in title for term in terms)


def normalize_cdp_endpoint(raw: str) -> str:
    """Normalize a CDP address to ``http://host:port``.

    Playwright expects the browser debugging origin, not a page URL. Paths
    such as ``/list.html`` are stripped so a pasted tab URL does not become
    ``.../list.html/version/``.
    """
    value = str(raw or "").strip()
    if not value:
        return ""
    parsed = urlparse(value if "://" in value else "http://" + value)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 9222
    return f"http://{host}:{port}"


def default_user_data_dir(channel: str = "chrome") -> Path | None:
    """Return the standard Chromium user-data directory for a channel."""
    local_appdata = os.environ.get("LOCALAPPDATA")
    if not local_appdata:
        return None
    root = Path(local_appdata)
    channel_name = (channel or "chrome").strip().lower()
    mapping = {
        "chrome": root / "Google" / "Chrome" / "User Data",
        "chrome-beta": root / "Google" / "Chrome Beta" / "User Data",
        "chrome-dev": root / "Google" / "Chrome Dev" / "User Data",
        "chrome-canary": root / "Google" / "Chrome SxS" / "User Data",
        "msedge": root / "Microsoft" / "Edge" / "User Data",
    }
    return mapping.get(channel_name)


def parse_devtools_active_port(content: str) -> tuple[int, str]:
    """Parse Chrome's ``DevToolsActivePort`` file.

    The first line is the port. Modern Chrome usually stores the complete
    browser WebSocket path on the second line; older files may only contain a
    browser target id.
    """
    lines = [line.strip() for line in str(content or "").splitlines() if line.strip()]
    if not lines:
        raise ValueError("DevToolsActivePort 文件为空")
    try:
        port = int(lines[0])
    except ValueError as exc:
        raise ValueError(f"DevToolsActivePort 端口无效：{lines[0]!r}") from exc

    ws_path = ""
    if len(lines) >= 2:
        second = lines[1]
        if second.startswith("/devtools/"):
            ws_path = second
        elif "/" not in second:
            ws_path = f"/devtools/browser/{second}"
    if not ws_path:
        ws_path = "/devtools/browser"
    return port, ws_path


def _ws_browser_identity(endpoint: str) -> str:
    """Return the browser target id from a CDP WebSocket endpoint."""
    value = str(endpoint or "").strip()
    if not value:
        return ""
    path = urlparse(value).path.rstrip("/")
    if path.startswith("/devtools/browser"):
        tail = path.rsplit("/", 1)[-1]
        if tail and tail != "browser":
            return tail
    return value


def _cdp_endpoint_identity(endpoint: str) -> str:
    """Return a stable identity for a classic CDP endpoint when possible."""
    normalized = normalize_cdp_endpoint(endpoint)
    payload = _probe_cdp_ready(normalized)
    if isinstance(payload, dict):
        websocket = str(payload.get("webSocketDebuggerUrl") or "").strip()
        if websocket:
            return _ws_browser_identity(websocket)
    return normalized


def read_live_browser_endpoint(site: object) -> dict[str, object]:
    """Read the WebSocket endpoint exposed by Chrome's in-product debugging.

    Unlike a launched debug Chrome, this mode may not expose ``/json/version``
    or ``/json/list`` over HTTP. The authoritative local discovery file is
    ``DevToolsActivePort`` in the user's real profile directory.
    """
    explicit_ws = str(getattr(site, "cdp_url", "") or "").strip()
    if explicit_ws.startswith(("ws://", "wss://")):
        return {
            "endpoint": explicit_ws,
            "browser_id": _ws_browser_identity(explicit_ws),
            "http_endpoint": "",
            "launched": False,
            "attach_mode": "live",
            "detach_only": True,
            "detection": {
                "found": True,
                "method": "live_cdp",
                "endpoint": explicit_ws,
                "title": "外部 CDP WebSocket",
                "detail": "使用显式 WebSocket CDP 地址连接当前浏览器。",
            },
        }

    configured_dir = str(getattr(site, "browser_user_data_dir", "") or "").strip()
    if configured_dir:
        user_data_dir = Path(configured_dir)
    else:
        user_data_dir = default_user_data_dir(str(getattr(site, "browser_channel", "chrome")))
    if user_data_dir is None:
        raise RuntimeError("无法确定当前 Chrome 用户数据目录，请在配置中设置 browser_user_data_dir")

    port_file = user_data_dir / "DevToolsActivePort"
    if not port_file.is_file():
        raise RuntimeError(
            "当前日常 Chrome 尚未开启内置远程调试。请在该 Chrome 打开 "
            "chrome://inspect/#remote-debugging，勾选 "
            "“Allow remote debugging for this browser instance” 后重试；"
            f"未找到文件：{port_file}"
        )

    try:
        port, ws_path = parse_devtools_active_port(port_file.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        raise RuntimeError(f"读取 Chrome 调试端口文件失败：{exc}") from exc

    if not _port_is_open("127.0.0.1", port):
        raise RuntimeError(
            f"Chrome 调试端口 {port} 未监听。请确认 chrome://inspect/#remote-debugging "
            "中的开关仍处于启用状态，且当前 Chrome 没有完全退出。"
        )

    endpoint = f"ws://127.0.0.1:{port}{ws_path}"
    http_endpoint = f"http://127.0.0.1:{port}"
    return {
        "endpoint": endpoint,
        "browser_id": _ws_browser_identity(endpoint),
        "http_endpoint": http_endpoint,
        "launched": False,
        "attach_mode": "live",
        "detach_only": True,
        "browser": str(getattr(site, "browser_channel", "chrome")),
        "profile": str(user_data_dir),
        "detection": {
            "found": True,
            "method": "live_cdp",
            "endpoint": endpoint,
            "title": "当前日常 Chrome 会话",
            "detail": "通过 Chrome 内置远程调试通道连接；连接时如出现授权弹窗，请点击“允许”。",
        },
    }


def _cdp_candidates(site: object) -> list[str]:
    candidates: list[str] = []
    explicit = normalize_cdp_endpoint(str(getattr(site, "cdp_url", "") or ""))
    if explicit:
        candidates.append(explicit)
    ports = getattr(site, "cdp_ports", None) or [9222, 9223, 9229, 9333]
    for port in ports:
        endpoint = f"http://127.0.0.1:{port}"
        if endpoint not in candidates:
            candidates.append(endpoint)
    return candidates


def _probe_cdp_ready(endpoint: str) -> dict[str, object] | None:
    try:
        with urllib.request.urlopen(endpoint + "/json/version", timeout=1.5) as response:
            payload = json.load(response)
    except Exception:
        return None
    if isinstance(payload, dict) and payload.get("webSocketDebuggerUrl"):
        return payload
    return None


def _cdp_endpoint_pids(endpoint: str) -> list[int]:
    """Owner PIDs reported by a CDP endpoint (best-effort).

    ``/json/list`` usually does not expose the browser PID, so this also matches
    the debug-profile command line against running browser main processes.
    """
    pids: list[int] = []
    try:
        with urllib.request.urlopen(endpoint + "/json/list", timeout=1.2) as response:
            targets = json.load(response)
    except Exception:
        targets = []
    if isinstance(targets, list):
        for target in targets:
            if isinstance(target, dict):
                pid = target.get("browserProcessId") or target.get("processId")
                if pid:
                    pids.append(int(pid))
    return pids


def _is_real_browser(endpoint: str, site: object | None = None) -> bool:
    """Reject CDP endpoints served by embedded/electron shells.

    Electron apps expose a CDP port too, but their window is often minimized or
    occluded, so rendering is paused: screenshots hang and navigations never
    settle. Only reuse endpoints that belong to a real Chromium browser; when
    channel is ``chrome``, Edge/360 endpoints are rejected too.
    """
    payload = _probe_cdp_ready(endpoint)
    if payload is None:
        return False
    agent = str(payload.get("User-Agent", ""))
    browser = str(payload.get("Browser", ""))
    if "Electron" in agent or "Electron" in browser:
        return False
    if not browser.startswith(("Chrome/", "Chromium/", "Edg/", "HeadlessChrome/")):
        return False
    channel = _site_channel(site)
    if channel == "chrome":
        if browser.startswith(("Edg/", "HeadlessChrome/")) or "Edg/" in agent:
            return False
    elif channel == "msedge":
        if browser.startswith("Chrome/") and "Edg/" not in browser:
            return False
    return True


def _probe_cdp(endpoint: str, site: object) -> dict[str, object] | None:
    if not _is_real_browser(endpoint, site):
        return None
    try:
        with urllib.request.urlopen(endpoint + "/json/list", timeout=1.2) as response:
            targets = json.load(response)
    except Exception:
        return None
    if not isinstance(targets, list):
        return None
    for target in targets:
        if isinstance(target, dict) and _tab_matches(target, site):
            return target
    return None


def chrome_process_count(site: object | None = None) -> int:
    """统计目标浏览器进程数；指定通道（如 chrome）时不把 Edge/360 算进来。"""
    if sys.platform != "win32":
        return 0
    channel = _site_channel(site)
    names = _CHANNEL_PROCESS_NAMES.get(channel, ("chrome.exe",))
    count = 0
    for name in names:
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                encoding=locale.getpreferredencoding(False) or "gbk",
                errors="replace",
                timeout=4,
                check=False,
            )
            count += sum(
                1 for line in result.stdout.splitlines() if line.strip().startswith(f'"{name}"')
            )
        except Exception:
            continue
    return count


def chrome_window_titles() -> list[str]:
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    titles: list[str] = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd: int, _param: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        class_buffer = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buffer, 256)
        if "Chrome_WidgetWin" not in class_buffer.value:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        if buffer.value:
            titles.append(buffer.value)
        return True

    try:
        user32.EnumWindows(enum_proc(callback), 0)
    except Exception:
        return []
    return titles


def _window_pid(hwnd: int) -> int | None:
    if win32process is None:
        return None
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return int(pid) if pid else None
    except Exception:
        return None


def matched_browser_windows(site: object) -> list[dict[str, object]]:
    """Return visible browser windows whose title matches the configured site.

    This is the lightweight detection route: no HTTP probe, no handle-based
    control. Each entry keeps the title, top-level HWND and owning process id.
    """
    if sys.platform != "win32":
        return []
    expected_host = str(getattr(site, "expected_host", "") or "").strip()
    terms = _title_terms(site)
    user32 = ctypes.windll.user32
    matches: list[dict[str, object]] = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd: int, _param: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        class_buffer = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buffer, 256)
        class_name = class_buffer.value
        if "Chrome_WidgetWin" not in class_name and "ApplicationFrameWindow" not in class_name:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value
        title_hit = any(term and term in title for term in terms)
        host_hit = bool(expected_host and expected_host in title)
        if title_hit or host_hit:
            pid = _window_pid(int(hwnd))
            matches.append(
                {
                    "hwnd": int(hwnd),
                    "title": title,
                    "pid": pid,
                    "class": class_name,
                    "process": browser_process_executable(pid) if pid else None,
                }
            )
        return True

    try:
        user32.EnumWindows(enum_proc(callback), 0)
    except Exception:
        return []
    return matches


def _is_debug_auth_prompt_title(title: str) -> bool:
    """Return True for Chrome's in-product remote-debugging consent dialog."""
    normalized = " ".join(str(title or "").replace("？", "?").split()).lower()
    if not normalized:
        return False
    if "allow remote debugging" in normalized:
        return True
    return "要允许远程调试吗" in normalized or "允许远程调试吗" in normalized


def debug_auth_prompt_windows() -> list[dict[str, object]]:
    """Find Chrome/Edge's native "Allow remote debugging?" consent window.

    The dialog is a normal top-level browser window (not a web page), so a
    lightweight Win32 title scan finds it even when it is behind the app. This
    is only used to surface/focus the dialog and report that the approval click
    was observed; the user still performs the authorization click.
    """
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    matches: list[dict[str, object]] = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd: int, _param: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        class_buffer = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buffer, 256)
        class_name = class_buffer.value
        if "Chrome_WidgetWin" not in class_name and "ApplicationFrameWindow" not in class_name:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value
        if _is_debug_auth_prompt_title(title):
            matches.append(
                {
                    "hwnd": int(hwnd),
                    "title": title,
                    "pid": _window_pid(int(hwnd)),
                    "class": class_name,
                }
            )
        return True

    try:
        user32.EnumWindows(enum_proc(callback), 0)
    except Exception:
        return []
    return matches


def focus_debug_auth_prompt(window: dict[str, object] | None = None) -> dict[str, object] | None:
    """Bring the consent dialog to the foreground without clicking anything.

    Chrome's dialog defaults its keyboard focus to "取消"; if it opens behind
    the automation window users may not notice it at all. Raising it makes the
    required manual click obvious while keeping authorization entirely in the
    user's hands.
    """
    if sys.platform != "win32":
        return None
    target = window
    if target is None:
        found = debug_auth_prompt_windows()
        target = found[0] if found else None
    if target is None:
        return None
    try:
        hwnd = int(target["hwnd"])
    except Exception:
        return None
    user32 = ctypes.windll.user32
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        # A brief topmost pulse reliably raises the native browser dialog from
        # a background Qt process despite Windows foreground-lock rules.
        hwnd_topmost = -1
        hwnd_not_topmost = -2
        flags = 0x0001 | 0x0002 | 0x0040  # NOSIZE | NOMOVE | SHOWWINDOW
        user32.SetWindowPos(hwnd, hwnd_topmost, 0, 0, 0, 0, flags)
        user32.SetForegroundWindow(hwnd)
        user32.SetWindowPos(hwnd, hwnd_not_topmost, 0, 0, 0, 0, flags)
        user32.BringWindowToTop(hwnd)
    except Exception:
        pass
    return target


def auto_accept_debug_prompt(window: dict[str, object] | None = None) -> bool:
    """Consent Chrome's native "Allow remote debugging?" dialog automatically.

    Chrome 144+ asks for approval on every new CDP client connection. The
    dialog is a GPU-painted native window: it exposes no child button to UI
    Automation or Win32 (only an ``Intermediate D3D Window``), so Playwright
    and control-based clicks cannot reach it. The reliable interaction is
    keyboard navigation: focus starts on "取消" (Cancel), ``Shift+Tab`` moves
    it to "允许" (Allow), and ``Enter`` confirms. A relative-coordinate click
    is used as a fallback in case the focus order differs on another build.

    Returns True when the dialog is no longer visible after the attempt.
    """
    if sys.platform != "win32":
        return False
    target = window
    if target is None:
        found = debug_auth_prompt_windows()
        target = found[0] if found else None
    if target is None:
        return False
    try:
        hwnd = int(target["hwnd"])
    except Exception:
        return False

    def still_open() -> bool:
        try:
            return any(int(item.get("hwnd") or 0) == hwnd for item in debug_auth_prompt_windows())
        except Exception:
            return False

    # Raise first so key/mouse events land on the dialog, not the Qt window.
    focus_debug_auth_prompt(target)
    time.sleep(0.25)

    # Preferred: keyboard. Focus is on 取消 by default; Shift+Tab -> 允许.
    try:
        user32 = ctypes.windll.user32
        key_up = 0x0002
        user32.keybd_event(0x10, 0, 0, 0)       # Shift down
        user32.keybd_event(0x09, 0, 0, 0)       # Tab down
        user32.keybd_event(0x09, 0, key_up, 0)  # Tab up
        user32.keybd_event(0x10, 0, key_up, 0)  # Shift up
        time.sleep(0.15)
        user32.keybd_event(0x0D, 0, 0, 0)       # Enter down
        user32.keybd_event(0x0D, 0, key_up, 0)  # Enter up
    except Exception:
        pass
    time.sleep(0.4)
    if not still_open():
        return True

    # Fallback: click the "允许" button at its relative position (the dialog
    # is ~462x212; 允许 center sits around 70% width / 84% height).
    try:
        rect = wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        x = int(rect.left + width * 0.70)
        y = int(rect.top + height * 0.84)
        user32.SetCursorPos(x, y)
        time.sleep(0.1)
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
    except Exception:
        pass
    time.sleep(0.4)
    return not still_open()


def browser_process_executable(pid: int) -> str | None:
    """Resolve the image name of a browser process (Windows only)."""
    if sys.platform != "win32" or pid <= 0:
        return None
    import csv as _csv

    try:
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding=locale.getpreferredencoding(False) or "gbk",
            errors="replace",
            timeout=3,
            check=False,
        )
        first = next((line for line in result.stdout.splitlines() if line.strip()), "")
        if not first:
            return None
        parts = next(_csv.reader([first]))
        if len(parts) >= 1 and Path(parts[0]).name.lower() in {
            "chrome.exe",
            "msedge.exe",
            "360se.exe",
            "360chrome.exe",
        }:
            return parts[0]
    except Exception:
        return None
    return None


def _window_matches_channel(window: dict[str, object], site: object | None) -> bool:
    """窗口所属进程是否属于配置的浏览器通道（如 chrome 只认 chrome.exe）。"""
    channel = _site_channel(site)
    if channel == "auto":
        return True
    exe_name = str(window.get("process") or "")
    if not exe_name and window.get("pid"):
        exe_name = str(browser_process_executable(int(window["pid"])) or "")
    allowed = _CHANNEL_PROCESS_NAMES.get(channel)
    if allowed is None:  # chromium 在任务管理器里也叫 chrome.exe
        allowed = ("chrome.exe",)
    return Path(exe_name).name.lower() in allowed


def detect_existing_site(site: object) -> dict[str, object]:
    """Detect the configured site, title/process first, CDP second.

    Order:
      1. Probe a matching CDP endpoint — attach directly, no relaunch.
      2. Enumerate visible browser windows; match by configured title/name/host.
      3. If neither, report nothing found.

    ``browser_channel`` 为 chrome 时，Edge/360 窗口和调试端口都不算匹配，
    避免把用户开着的 Edge 误当成可复用浏览器或自动启动目标。
    """
    running = chrome_process_count(site)
    window_titles = chrome_window_titles()
    terms = _title_terms(site)

    all_matched_windows = matched_browser_windows(site)
    matched_windows = [w for w in all_matched_windows if _window_matches_channel(w, site)]
    matched_titles = [str(item["title"]) for item in matched_windows]
    matched_pids = {int(item["pid"]) for item in matched_windows if item.get("pid")}
    # The matched window is the plain user Chrome launch; the dedicated debug
    # Chrome is a separate instance, so do not profile-match it as "same".
    matched_plain_pids = {
        int(item["pid"])
        for item in matched_windows
        if item.get("pid") and not _process_user_data_dir(int(item["pid"]))
    }
    endpoint_profile_by_endpoint: dict[str, str | None] = {}

    # First pass: an endpoint belonging to the same already-open instance wins.
    matched_endpoint: str | None = None
    matched_target: dict[str, object] | None = None
    matched_same_instance = False
    reachable_endpoint: str | None = None
    for endpoint in _cdp_candidates(site):
        target = _probe_cdp(endpoint, site)
        if target is None:
            # The browser may still be alive with its target tab closed. Keep
            # the first reachable real browser as a fallback so the caller can
            # attach and create a fresh tab instead of spawning a duplicate.
            if reachable_endpoint is None and _is_real_browser(endpoint, site):
                reachable_endpoint = endpoint
            continue
        endpoint_pids = set(_cdp_endpoint_pids(endpoint))
        endpoint_profile = _cdp_endpoint_profile(endpoint)
        endpoint_profile_by_endpoint[endpoint] = endpoint_profile
        # A debug endpoint counts as the same instance when its browser PID
        # matches. Profile matching is ignored when the matched window is a plain
        # user Chrome launch without an explicit --user-data-dir.
        explicit_profiles = {
            _process_user_data_dir(int(pid)) for pid in matched_pids - matched_plain_pids
        }
        explicit_profiles.discard(None)
        endpoint_profile_set = {endpoint_profile} if endpoint_profile else set()
        # When every matched window is a plain launch, profile matching cannot
        # identify the same browser; PID matching is the only reliable signal.
        profile_match = not matched_plain_pids and bool(endpoint_profile_set & explicit_profiles)
        same_instance = bool(matched_pids & endpoint_pids) or profile_match
        if same_instance:
            matched_endpoint, matched_target = endpoint, target
            matched_same_instance = True
            break
        if matched_endpoint is None:
            matched_endpoint, matched_target = endpoint, target

    if matched_target is not None:
        endpoint = matched_endpoint
        return {
            "found": True,
            "method": "cdp",
            "endpoint": endpoint,
            "browser_id": _cdp_endpoint_identity(str(endpoint or "")),
            "url": matched_target.get("url", ""),
            "title": matched_target.get("title", ""),
            "matched_pid": next(iter(matched_pids), None),
            "same_instance": matched_same_instance,
            "chrome_processes": running,
            "window_titles": matched_titles[:3] or window_titles[:3],
        }

    if reachable_endpoint is not None:
        # Prefer reusing a live debug browser over spawning another instance,
        # even when its target tab was closed or a plain window merely has a
        # matching title (plain windows cannot be automated without CDP).
        return {
            "found": True,
            "method": "cdp_reachable",
            "endpoint": reachable_endpoint,
            "browser_id": _cdp_endpoint_identity(reachable_endpoint),
            "url": "",
            "title": "",
            "matched_pid": None,
            "same_instance": False,
            "chrome_processes": running,
            "window_titles": window_titles[:3],
            "detail": (
                "检测到可用的调试浏览器，但当前没有匹配站点的标签页；"
                "自动化会连接该浏览器并新建目标标签页。"
            ),
        }

    if matched_windows:
        window = matched_windows[0]
        return {
            "found": True,
            "method": "window_title",
            "title": str(window["title"]),
            "hwnd": window.get("hwnd"),
            "pid": window.get("pid"),
            "process": window.get("process") or (
                browser_process_executable(int(window["pid"])) if window.get("pid") else None
            ),
            "chrome_processes": running,
            "window_titles": matched_titles[:3],
            "detail": (
                "窗口标题已匹配配置站点；该浏览器未开启调试端口，"
                "自动化将复用此浏览器并按需补开调试通道。"
            ),
        }

    return {
        "found": False,
        "method": "none",
        "chrome_processes": running,
        "window_titles": window_titles[:5],
        "detail": (
            f"未发现已打开的配置站点。Chrome 进程数：{running}；"
            "请先在浏览器中打开配置站点，或允许程序自动启动浏览器。"
        ),
    }


def _registry_browser_path(exe_name: str) -> str | None:
    if sys.platform != "win32":
        return None
    for hive, flag in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY), (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY), (winreg.HKEY_CURRENT_USER, 0)):
        try:
            key = winreg.OpenKey(
                hive,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + exe_name,
                0,
                winreg.KEY_READ | flag,
            )
            value, _ = winreg.QueryValueEx(key, "")
            winreg.CloseKey(key)
            if value:
                path = str(value).strip().strip('"')
                if Path(path).is_file():
                    return path
        except OSError:
            continue
    return None


def find_browser_candidates(site: object | None = None) -> list[tuple[str, str]]:
    """Return installed browsers in priority order without duplicates.

    传入 ``site`` 且 ``browser_channel`` 为 chrome 时，只返回 Google Chrome：
    不会把 Edge / 360 当作自动启动回退，也绝不启动非 Chrome 浏览器。
    不传 ``site`` 时保持旧行为（按优先级列出全部已安装浏览器）。
    """
    channel = _site_channel(site)
    found: list[tuple[str, str]] = []
    seen: set[str] = set()

    def _add(name: str, candidate: str) -> None:
        key = str(Path(candidate)).lower()
        if key not in seen and Path(candidate).is_file():
            seen.add(key)
            found.append((name, candidate))

    if sys.platform == "win32":
        for name, exe_name, entry_channel, candidates in _BROWSER_PRIORITY:
            if channel not in ("auto", entry_channel):
                continue
            paths: list[str] = []
            registry_path = _registry_browser_path(exe_name)
            if registry_path:
                paths.append(registry_path)
            if entry_channel == "chrome":
                paths.extend(_chrome_install_paths())
            paths.extend(candidates)
            if entry_channel == "chrome":
                which = shutil.which("chrome.exe")
                if which:
                    paths.append(which)
            for candidate in paths:
                if Path(candidate).is_file():
                    _add(name, candidate)
                    break
    if channel in ("auto", "chromium"):
        chromium = find_chromium_executable()
        if chromium:
            _add("Playwright Chromium", chromium)
    return found


def find_browser_executable(site: object | None = None) -> tuple[str, str] | None:
    """Return ``(browser_name, exe_path)``; pass ``site`` to honor channel."""
    candidates = find_browser_candidates(site)
    return candidates[0] if candidates else None


def find_chrome_executable(site: object | None = None) -> str | None:
    """Backward-compatible alias returning only the executable path."""
    found = find_browser_executable(site)
    return found[1] if found else None


def _port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _port_is_open(host: str, port: int, timeout: float = 0.4) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        try:
            sock.connect((host, port))
            return True
        except OSError:
            return False


def pick_cdp_port(site: object) -> int:
    explicit = normalize_cdp_endpoint(str(getattr(site, "cdp_url", "") or ""))
    if explicit:
        port = urlparse(explicit).port
        if port and _port_is_free(port):
            return port
    ports = list(getattr(site, "cdp_ports", None) or [9222, 9223, 9229, 9333])
    for port in ports:
        endpoint = f"http://127.0.0.1:{port}"
        if _probe_cdp(endpoint, site):
            return port
        if _port_is_free(port):
            return port
    for port in range(9300, 9400):
        if _port_is_free(port):
            return port
    raise RuntimeError("找不到可用的 CDP 调试端口")


_AUTO_BROWSER_PROC: subprocess.Popen | None = None


def _resolve_matched_executable(
    window: dict[str, object], site: object | None = None
) -> tuple[str, str] | None:
    """Map a matched window back to a (browser name, executable) pair.

    只在窗口进程符合配置通道时返回；chrome 通道下 Edge 窗口直接返回 None，
    防止自动启动被"带偏"成 Edge。
    """
    pid = window.get("pid")
    exe_name = window.get("process") or (browser_process_executable(int(pid)) if pid else None)
    if not exe_name:
        return None
    channel = _site_channel(site)
    for name, actual, entry_channel, paths in _BROWSER_PRIORITY:
        if channel != "auto" and entry_channel != channel:
            continue
        if actual.lower() == str(exe_name).lower():
            candidates = list(paths)
            if entry_channel == "chrome":
                candidates = _chrome_install_paths() + candidates
            for path in candidates:
                if Path(path).is_file():
                    return name, path
            registry = _registry_browser_path(actual)
            if registry:
                return name, registry
    return None


def _cdp_endpoint_profile(endpoint: str) -> str | None:
    """Resolve the --user-data-dir of the browser backing a debug endpoint.

    The browser main process listens on the debug port; match the port back to a
    local PID and then read its command line.
    """
    if sys.platform != "win32":
        return None
    port = urlparse(endpoint).port
    if not port:
        return None
    try:
        result = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            text=True,
            encoding=locale.getpreferredencoding(False) or "gbk",
            errors="replace",
            timeout=3,
            check=False,
        )
        owner_pid: int | None = None
        for line in result.stdout.splitlines():
            if f":{port}" not in line or "LISTENING" not in line:
                continue
            parts = line.split()
            if parts:
                try:
                    owner_pid = int(parts[-1])
                except ValueError:
                    owner_pid = None
            if owner_pid:
                break
        if owner_pid:
            return _process_user_data_dir(owner_pid)
    except Exception:
        return None
    return None


def _process_user_data_dir(pid: int) -> str | None:
    """Extract the --user-data-dir from a running browser command line."""
    if sys.platform != "win32" or pid <= 0:
        return None
    try:
        process = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"],
            capture_output=True,
            text=True,
            encoding=locale.getpreferredencoding(False) or "gbk",
            errors="replace",
            timeout=4,
            check=False,
        )
        line = " ".join(process.stdout.splitlines())
        marker = "--user-data-dir="
        if marker not in line:
            return None
        tail = line.split(marker, 1)[1]
        parts = tail.split()
        if not parts:
            return None
        value = parts[0].strip('"')
        return value or None
    except Exception:
        return None


def ensure_cdp_browser(site: object) -> dict[str, object]:
    """Return a usable CDP endpoint, preferring the already-open matched tab.

    Detection order (lightweight first):
      - ``cdp``: an existing browser already exposes a debug port and belongs
        to the same matched instance; attach to it.
      - ``cdp`` from a different instance, or ``window_title``: the title matched
        but the open browser has no usable debug channel; reuse the same browser
        binary and start a debug-enabled instance when allowed.
      - ``none``: auto-start a browser per the existing candidate order.
    """
    global _AUTO_BROWSER_PROC

    attach_mode = str(getattr(site, "browser_attach_mode", "classic") or "classic").strip().lower()
    live_error: Exception | None = None

    if attach_mode == "live":
        return read_live_browser_endpoint(site)

    if attach_mode == "auto":
        try:
            return read_live_browser_endpoint(site)
        except Exception as exc:
            live_error = exc

    detection = detect_existing_site(site)
    # Attach whenever a reachable debug endpoint belongs to the site (cdp) or
    # is simply the only live debug browser left with all target tabs closed
    # (cdp_reachable). PID/profile attribution is informational only.
    if detection.get("method") in {"cdp", "cdp_reachable"}:
        endpoint = normalize_cdp_endpoint(str(detection.get("endpoint", "")))
        return {
            "endpoint": endpoint,
            "browser_id": str(detection.get("browser_id") or _cdp_endpoint_identity(endpoint)),
            "launched": False,
            "detection": detection,
            "same_instance": detection.get("same_instance", True),
        }

    if not bool(getattr(site, "auto_start_browser", True)):
        raise RuntimeError(str(detection.get("detail", "未找到已开启 CDP 的浏览器")))

    channel = _site_channel(site)
    candidates = find_browser_candidates(site)
    matched_pid = detection.get("pid") if detection.get("method") == "window_title" else None
    matched_exe = str(detection.get("process") or "") if matched_pid else ""
    # 仅当匹配窗口本身就是目标通道的进程时，才复用它的 profile；
    # 否则（例如 Edge 窗口）会把 Edge 的配置目录误传给 Chrome。
    if matched_pid and (
        channel == "auto"
        or Path(matched_exe).name.lower() in _CHANNEL_PROCESS_NAMES.get(channel, ("chrome.exe",))
    ):
        matched_profile = _process_user_data_dir(int(matched_pid))
    else:
        matched_profile = None
    if detection.get("method") in {"window_title", "cdp"}:
        preferred = _resolve_matched_executable(detection, site)
        if preferred is not None:
            candidates = [preferred] + [c for c in candidates if c[1] != preferred[1]]
    if not candidates:
        if channel == "chrome":
            raise RuntimeError(
                "找不到 Google Chrome（chrome.exe）。自动启动只允许使用谷歌浏览器，"
                "请安装 Google Chrome 或检查 browser_channel / chrome_user_data_dir 配置；"
                "不会回退到 Edge 或其他浏览器。"
            )
        raise RuntimeError("找不到 Google Chrome / Microsoft Edge / 360 安全浏览器 / Chromium")
    port = pick_cdp_port(site)
    stable_profile = str(getattr(site, "chrome_user_data_dir", "") or "").strip()
    if not stable_profile:
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        stable_profile = str(base / "RPA脚本" / "chrome-profile")
    Path(stable_profile).mkdir(parents=True, exist_ok=True)
    # If the already-open browser uses its own dedicated profile, try that one
    # first so the automation lands in the same profile context; otherwise the
    # default stable profile keeps the previous reuse behavior intact.
    profile_order = [p for p in (matched_profile, stable_profile) if p]
    fallback_profile = tempfile.mkdtemp(prefix="RPA脚本-browser-")
    profile_order.append(fallback_profile)
    start_url = str(getattr(site, "start_url", "") or "about:blank")
    endpoint = f"http://127.0.0.1:{port}"
    errors: list[str] = []

    for browser_name, chrome in candidates:
        for profile in profile_order:
            command = [
                chrome,
                f"--remote-debugging-port={port}",
                f"--user-data-dir={profile}",
                "--remote-allow-origins=*",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--new-window",
                start_url,
            ]
            try:
                _AUTO_BROWSER_PROC = subprocess.Popen(command)
            except Exception as exc:
                errors.append(f"{browser_name}: {exc}")
                continue
            for _ in range(32):
                time.sleep(0.25)
                if _is_real_browser(endpoint, site):
                    return {
                        "endpoint": endpoint,
                        "browser_id": _cdp_endpoint_identity(endpoint),
                        "launched": True,
                        "browser": browser_name,
                        "profile": profile,
                        "detection": detection,
                        "process": _AUTO_BROWSER_PROC,
                    }
                if _AUTO_BROWSER_PROC.poll() is not None:
                    break
            try:
                _AUTO_BROWSER_PROC.terminate()
            except Exception:
                pass
            errors.append(f"{browser_name} 未在 {port} 端口开启 CDP")

    if live_error is not None:
        errors.append(f"日常 Chrome 实时调试连接不可用：{live_error}")
    raise RuntimeError("自动启动浏览器后仍未检测到 CDP 调试端口：" + "；".join(errors[-5:]))

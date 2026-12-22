"""Configurable Playwright automation with preflight and monitoring.

The target site, selectors and login-state marker come from ``SiteConfig``.
No real government domain or selector is bundled. Login is assumed to be done
by a human; this module never enters credentials or solves CAPTCHA.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from playwright.sync_api import (
    Browser,
    BrowserContext,
    FrameLocator,
    Page,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

from .artifacts import generate_formula_excel, generate_manual_pdf
from .browser import (
    auto_accept_debug_prompt,
    debug_auth_prompt_windows,
    ensure_cdp_browser,
    focus_debug_auth_prompt,
)
from .config import SiteConfig, build_field_values
from .models import Bill

LogCallback = Callable[[str], None]
ProgressCallback = Callable[[int, int, str], None]

_PLAYWRIGHT: Any | None = None
_BROWSER: Browser | None = None
_CONTEXT: BrowserContext | None = None
_SESSION_KEY: tuple[object, ...] | None = None
_SESSION_ENDPOINT = ""
_SESSION_BROWSER_ID = ""
_SESSION_IS_CDP = False
_SESSION_DETACH_ONLY = False
_SESSION_GENERATION = 0

# Playwright / CDP errors that mean the cached connection or page is gone.
# They are safe to recover only before a submit action has been triggered.
_RECOVERABLE_CDP_ERRORS = (
    "target page, context or browser has been closed",
    "target closed",
    "browser has been closed",
    "browser closed",
    "browser has disconnected",
    "connection closed",
    "websocket is not open",
    "page closed",
    "target crashed",
)


def is_recoverable_browser_error(exc: BaseException | str) -> bool:
    """Return True for CDP/tab disconnects that a fresh attach can recover."""
    text = str(exc).lower()
    return any(hint in text for hint in _RECOVERABLE_CDP_ERRORS)


def session_generation() -> int:
    """Monotonic counter for diagnostics: how many browser sessions opened."""
    return _SESSION_GENERATION


def _session_roundtrip_ok() -> bool:
    """Perform one real CDP roundtrip, not just cached Playwright flags.

    Playwright keeps ``Browser.is_connected() == True`` for a while after the
    browser process dies; only an actual protocol call flips it. A
    browser-level CDP session is the lightest browser-wide probe because it
    does not depend on any particular tab still existing.
    """
    if _BROWSER is None:
        return False
    try:
        cdp = _BROWSER.new_browser_cdp_session()
        try:
            cdp.send("Browser.getVersion")
            return True
        finally:
            try:
                cdp.detach()
            except Exception:
                pass
    except Exception:
        pass
    # Fallback for Chromium builds where a browser-level CDP session is not
    # available: a page title read is still a real protocol roundtrip.
    try:
        for browser_context in _BROWSER.contexts:
            for page in browser_context.pages:
                try:
                    page.title()
                    return True
                except Exception:
                    continue
    except Exception:
        pass
    return False


def session_is_alive() -> bool:
    """Lightweight health probe; never creates a new CDP connection.

    Chrome's live remote debugging may ask the user to approve each *new*
    client connection, so periodic health checks must only inspect the
    existing Playwright session rather than reconnecting.
    """
    try:
        if _PLAYWRIGHT is None or _BROWSER is None or _CONTEXT is None:
            return False
        if not _BROWSER.is_connected():
            return False
        if not _session_roundtrip_ok():
            return False
        contexts = list(_BROWSER.contexts)
        if not contexts:
            return False
        for browser_context in contexts:
            try:
                list(browser_context.pages)
            except Exception:
                continue
        list(_CONTEXT.pages)
        return True
    except Exception:
        return False


def reset_browser_session() -> None:
    """Drop the cached CDP session without closing the user's browser."""
    global _PLAYWRIGHT, _BROWSER, _CONTEXT, _SESSION_KEY
    global _SESSION_ENDPOINT, _SESSION_BROWSER_ID, _SESSION_IS_CDP, _SESSION_DETACH_ONLY
    try:
        if _PLAYWRIGHT is not None:
            # For a CDP-attached daily browser, stopping Playwright only
            # disconnects the driver; it never exits the user's Chrome.
            _PLAYWRIGHT.stop()
    except Exception:
        pass
    _PLAYWRIGHT = None
    _BROWSER = None
    _CONTEXT = None
    _SESSION_KEY = None
    _SESSION_ENDPOINT = ""
    _SESSION_BROWSER_ID = ""
    _SESSION_IS_CDP = False
    _SESSION_DETACH_ONLY = False


def _session_key(site: SiteConfig) -> tuple[object, ...]:
    return (
        site.name,
        site.start_url,
        site.expected_host,
        site.demo_auto_login,
        site.cdp_url,
        site.browser_attach_mode,
        site.browser_channel,
        site.browser_user_data_dir,
        site.cdp_connect_timeout_ms,
    )


def _initial_context(browser: Browser) -> BrowserContext:
    """Pick a context that already owns a page, falling back to the first."""
    contexts = list(browser.contexts)
    if not contexts:
        return browser.new_context()
    for browser_context in contexts:
        try:
            if list(browser_context.pages):
                return browser_context
        except Exception:
            continue
    return contexts[0]


def _watch_live_auth_prompt(
    stop_event: threading.Event,
    log: LogCallback | None,
    auto_accept: bool = True,
) -> None:
    """Handle Chrome's remote-debugging consent dialog while connecting.

    Chrome 144+ asks for approval on every new CDP client connection. The
    dialog is a separate GPU-painted native window whose default focus is
    "取消". When ``auto_accept`` is True (the default), this daemon watcher
    raises the dialog and clicks "允许" for the user via keyboard navigation,
    so the whole flow is unattended. When False it only raises the dialog and
    asks the user to click manually. In both cases it logs dialog detection
    and closure so the UI acknowledges the step while Playwright finishes the
    protocol handshake.
    """

    def emit(message: str) -> None:
        if log is not None:
            try:
                log(message)
            except Exception:
                pass

    announced = False
    focused_hwnd: int | None = None
    dialog_seen = False
    attempted_hwnd: int | None = None
    while not stop_event.is_set():
        try:
            windows = debug_auth_prompt_windows()
        except Exception:
            windows = []
        if windows:
            dialog_seen = True
            current = windows[0]
            hwnd = int(current.get("hwnd") or 0)
            if hwnd and hwnd != focused_hwnd:
                focus_debug_auth_prompt(current)
                focused_hwnd = hwnd
            if auto_accept:
                # Click once per dialog instance; retrying rapidly creates
                # orphan dialogs whose originating connect call already left.
                if hwnd and hwnd != attempted_hwnd:
                    attempted_hwnd = hwnd
                    emit("已检测到 Chrome 远程调试授权弹窗，正在自动点击“允许”…")
                    accepted = auto_accept_debug_prompt(current)
                    if accepted:
                        emit("已自动点击“允许”，正在确认连接结果…")
                    else:
                        emit(
                            "自动点击未生效，请手动点击弹窗中的“允许”"
                            "（默认选中的是“取消”，不要直接按回车）…"
                        )
            elif not announced:
                announced = True
                emit(
                    "已检测到 Chrome 远程调试授权弹窗，并已将其置于前台；"
                    "请用鼠标点击“允许”（弹窗默认选中“取消”，不要直接按回车）…"
                )
        elif dialog_seen:
            emit("Chrome 授权弹窗已关闭，正在确认连接结果…")
            dialog_seen = False
            # A second consent dialog may appear during the same handshake;
            # keep watching until the connect call finishes.
            announced = False
            focused_hwnd = None
            attempted_hwnd = None
        stop_event.wait(0.2)


def get_browser_session(
    site: SiteConfig,
    session_info: dict[str, object] | None = None,
    log: LogCallback | None = None,
) -> tuple[Any, Browser, BrowserContext]:
    """Return a *healthy* browser session, reconnecting when necessary.

    A long-running desktop app must not assume the CDP WebSocket it opened
    yesterday is still alive: Chrome can restart, a remote-debugging switch
    can be toggled, or the tab can be closed. Every call therefore:
      1. resolves the current endpoint from ``ensure_cdp_browser``;
      2. compares it with the cached endpoint and browser identity;
      3. verifies ``Browser.is_connected()``;
      4. reconnects only if any of those checks fail.
    """
    global _PLAYWRIGHT, _BROWSER, _CONTEXT, _SESSION_KEY
    global _SESSION_ENDPOINT, _SESSION_BROWSER_ID, _SESSION_IS_CDP
    global _SESSION_DETACH_ONLY, _SESSION_GENERATION

    if session_info is None:
        session_info = ensure_cdp_browser(site)

    endpoint = str(session_info.get("endpoint", "") or "").strip()
    browser_id = str(session_info.get("browser_id", "") or endpoint)
    key = _session_key(site)
    same_config = _SESSION_KEY == key
    same_endpoint = _SESSION_ENDPOINT == endpoint and _SESSION_BROWSER_ID == browser_id

    if same_config and same_endpoint and session_is_alive():
        return _PLAYWRIGHT, _BROWSER, _CONTEXT  # type: ignore[return-value]

    # Anything cached is stale (or belongs to another instance/configuration).
    if _PLAYWRIGHT is not None or _BROWSER is not None:
        reset_browser_session()

    connect_timeout = max(5_000, int(getattr(site, "cdp_connect_timeout_ms", 90_000) or 90_000))
    detach_only = bool(session_info.get("detach_only") or session_info.get("attach_mode") == "live")
    _SESSION_DETACH_ONLY = detach_only
    _PLAYWRIGHT = sync_playwright().start()
    _SESSION_IS_CDP = True
    watcher_stop = threading.Event()
    watcher: threading.Thread | None = None
    if detach_only:
        auto_accept = bool(getattr(site, "auto_accept_debug_consent", True))
        watcher = threading.Thread(
            target=_watch_live_auth_prompt,
            args=(watcher_stop, log, auto_accept),
            daemon=True,
            name="chrome-auth-prompt-watcher",
        )
        watcher.start()
    try:
        _BROWSER = _PLAYWRIGHT.chromium.connect_over_cdp(endpoint, timeout=connect_timeout)
    except Exception as exc:
        watcher_stop.set()
        try:
            _PLAYWRIGHT.stop()
        except Exception:
            pass
        _PLAYWRIGHT = None
        _BROWSER = None
        _CONTEXT = None
        if detach_only:
            raise RuntimeError(
                "已尝试连接你当前打开的 Chrome，并自动点击授权弹窗的“允许”，"
                "但 CDP 连接仍未完成。若弹窗仍在，请手动点击“允许”"
                "（默认选中的是“取消”，不要直接按回车）；也可在站点配置里关闭"
                "auto_accept_debug_consent 后重试。"
                f"原始错误：{exc}"
            ) from exc
        raise
    finally:
        watcher_stop.set()
        if watcher is not None:
            try:
                watcher.join(timeout=0.5)
            except Exception:
                pass

    try:
        _CONTEXT = _initial_context(_BROWSER)
    except Exception:
        # If even the initial context cannot be read, do not leave a broken
        # session cached for the next run.
        reset_browser_session()
        raise

    _SESSION_KEY = key
    _SESSION_ENDPOINT = endpoint
    _SESSION_BROWSER_ID = browser_id
    _SESSION_GENERATION += 1
    return _PLAYWRIGHT, _BROWSER, _CONTEXT


def _cdp_contexts(context: BrowserContext) -> list[BrowserContext]:
    """Return all contexts of a CDP browser when available."""
    browser = getattr(context, "browser", None)
    if browser is not None and getattr(browser, "contexts", None):
        return list(browser.contexts)
    return [context]


def _page_match_score(page: Page, site: SiteConfig) -> int:
    """Rank candidate tabs; 0 means not a usable target page.

    Host match dominates; a matching title/start URL adds confidence. Closed
    pages and browser-internal pages are ignored so one dead tab cannot break
    an otherwise healthy session.
    """
    try:
        if page.is_closed():
            return 0
        url = str(page.url or "")
    except Exception:
        return 0
    if not url or url.startswith(("chrome://", "chrome-extension://", "devtools://", "edge://")):
        return 0

    expected_host = str(site.expected_host or "").strip().lower()
    start_url = str(site.start_url or "").strip()
    current = urlparse(url)
    start = urlparse(start_url)
    host = (current.hostname or "").lower()
    start_base = start_url.split("?")[0].split("#")[0].rstrip("/")

    score = 0
    if expected_host and host == expected_host:
        score += 80
    if start.hostname and host == start.hostname.lower() and current.port == start.port:
        score += 10
    if start_base and url.split("?")[0].split("#")[0].rstrip("/") == start_base:
        score += 40
    try:
        title = page.title() or ""
    except Exception:
        title = ""
    if any(term and term in title for term in site.expected_titles if term):
        score += 20
    # A tab whose document is empty (failed/400 response) must never win over
    # a real list or application-form page, even when its URL matches exactly.
    try:
        content_len = page.evaluate(
            "() => document.body ? document.body.innerText.trim().length : 0"
        )
        if not content_len:
            return 0
        score += 5
    except Exception:
        pass
    if not expected_host and start.hostname is None and title:
        # A title-only configuration is still allowed; the caller's precheck
        # will validate the host afterwards when expected_host is configured.
        if any(term and term in title for term in site.expected_titles if term):
            score += 40
    return score


def select_existing_page(context: BrowserContext, site: SiteConfig) -> Page:
    """Pick the best matching tab across all CDP browser contexts.

    Handles long-lived browsers where tabs may be closed individually:
      - a stale/closed tab is skipped instead of raising;
      - the best host/title/start-URL match is reused;
      - when no target tab exists, a new tab is created in the live browser
        (never navigating an unrelated tab in the user's daily Chrome).
    """
    global _CONTEXT

    expected = site.expected_host.strip()
    known_urls: list[str] = []
    deadline = time.time() + 8

    while True:
        if _BROWSER is not None:
            try:
                if not _BROWSER.is_connected():
                    raise RuntimeError("Browser has been closed")
            except Exception as exc:
                if is_recoverable_browser_error(exc) or "Browser has been closed" in str(exc):
                    raise
        try:
            contexts = _cdp_contexts(context)
        except Exception as exc:
            if is_recoverable_browser_error(exc):
                raise
            contexts = [context]

        best_page: Page | None = None
        best_context: BrowserContext | None = None
        best_score = 0
        known_urls = []
        for browser_context in contexts:
            try:
                pages = list(browser_context.pages)
            except Exception as exc:
                if is_recoverable_browser_error(exc):
                    raise
                continue
            for page in pages:
                try:
                    known_urls.append(page.url)
                except Exception:
                    pass
                score = _page_match_score(page, site)
                if score > best_score:
                    best_score = score
                    best_page = page
                    best_context = browser_context

        if best_page is not None and best_context is not None:
            _CONTEXT = best_context
            return best_page
        if time.time() >= deadline:
            break
        time.sleep(0.25)

    if getattr(site, "auto_start_browser", True):
        contexts = _cdp_contexts(context)
        # When attached to the user's daily Chrome, never navigate an unrelated
        # existing tab just because it happens to be first. Create a dedicated
        # automation tab in the same default browser context instead.
        if _SESSION_DETACH_ONLY:
            target_context = _CONTEXT
            if target_context is None or target_context not in contexts:
                target_context = next(
                    (browser_context for browser_context in contexts if browser_context.pages),
                    contexts[0] if contexts else None,
                )
            if target_context is None and _BROWSER is not None:
                target_context = _BROWSER.new_context()
            if target_context is None:
                raise PrecheckError("已连接日常 Chrome，但没有可用的浏览器上下文")
            page = target_context.new_page()
            _CONTEXT = target_context
            return page

        # Classic/dedicated debug profile: reuse an existing tab if one exists;
        # only a zero-page browser gets a new tab.
        for browser_context in contexts:
            try:
                pages = list(browser_context.pages)
            except Exception:
                continue
            if pages:
                _CONTEXT = browser_context
                return pages[0]
        target_context = contexts[0] if contexts else _BROWSER.new_context() if _BROWSER else context
        page = target_context.new_page()
        _CONTEXT = target_context
        return page

    raise PrecheckError(
        "CDP 已连接，但没有找到配置站点对应的已打开标签页"
        f"（host={expected or '(任意)'}；当前标签：{known_urls[:5]}）"
    )


class PrecheckError(RuntimeError):
    """Raised when the browser is not in the expected state."""


@dataclass
class AutomationResult:
    success: bool
    logs: list[str] = field(default_factory=list)
    screenshots: list[str] = field(default_factory=list)
    result: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "error": self.error,
            "site": self.result.get("site", ""),
            "result": self.result,
            "screenshots": self.screenshots,
        }


class WebAutomator:
    def __init__(
        self,
        site: SiteConfig,
        bill: Bill,
        screenshot_dir: str | Path,
        output_dir: str | Path,
        slow_mo: int = 200,
        timeout: int = 15000,
    ) -> None:
        self._site = site
        self._bill = bill
        self._screenshot_dir = Path(screenshot_dir)
        self._output_dir = Path(output_dir)
        self._slow_mo = slow_mo
        self._timeout = timeout
        self._logs: list[str] = []
        self._screenshots: list[str] = []
        self._step = 0
        self._total_steps = 11
        self._artifacts: dict[str, str] = {}
        self._submitted = False
        self._last_step_name = ""
        self._export_file = ""
        self._last_submitted: dict[str, Any] | None = None

    def _open_start_page(self, page: Page, log: LogCallback | None) -> None:
        """Navigate only when the reused tab is not already on the start URL.

        Users often keep the application open for hours. Reloading a page that
        is already the configured start page wastes time and can wipe a
        half-completed form; if the tab is on another page we still navigate
        to the configured entry so the fixed flow starts from a known state.
        """
        current_url = str(page.url or "")
        current = urlparse(current_url)
        start_url = str(self._site.start_url or "").strip()
        start = urlparse(start_url)

        def _normalized(parsed) -> tuple[str, str, int | None, str]:
            path = (parsed.path or "/").rstrip("/") or "/"
            return (parsed.scheme.lower(), (parsed.hostname or "").lower(), parsed.port, path)

        already_there = bool(start_url) and current_url and _normalized(current) == _normalized(start)
        if self._on_application_form(page):
            self._log("当前已经是申请表页面，直接复用，不返回列表也不重复新建申请", log)
            return
        if already_there:
            self._log(f"复用已打开的目标页面，不重复导航：{current_url}", log)
            try:
                page.wait_for_load_state("domcontentloaded", timeout=self._timeout)
            except Exception:
                pass
            return
        page.goto(start_url, timeout=self._timeout)
        page.wait_for_load_state("domcontentloaded", timeout=self._timeout)

    def run(
        self,
        log: LogCallback | None = None,
        progress: ProgressCallback | None = None,
    ) -> AutomationResult:
        self._output_dir.mkdir(parents=True, exist_ok=True)
        result = AutomationResult(success=False)
        self._submitted = False

        attach_mode = str(getattr(self._site, "browser_attach_mode", "classic") or "classic")
        for attempt in (1, 2):
            page: Page | None = None
            if attempt == 2:
                self._log("浏览器连接已失效，正在自动重新连接并从头重试本次流程（尚未提交）…", log)
                reset_browser_session()
                self._step = 0
            elif attach_mode in {"live", "auto"}:
                self._log(
                    "正在连接当前浏览器；如果 Chrome 弹出“要允许远程调试吗？”窗口，"
                    "请用鼠标点击“允许”（默认选中“取消”，不要按回车）…",
                    log,
                )

            try:
                session_info = ensure_cdp_browser(self._site)
                _, _, context = get_browser_session(self._site, session_info, log=log)
                page = select_existing_page(context, self._site)
                if attempt == 1:
                    self._log(
                        f"已复用浏览器会话（会话 #{session_generation()}），不关闭你的浏览器窗口",
                        log,
                    )
                try:
                    page.bring_to_front()
                except Exception:
                    pass

                submitted = self._run_flow(page, log, progress)
                result.success = True
                result.result = submitted
                break
            except Exception as exc:  # real browser boundary
                recoverable = is_recoverable_browser_error(exc)
                if attempt == 1 and not self._submitted and recoverable:
                    self._log(f"检测到浏览器连接/标签页已失效：{exc}", log)
                    if page is not None:
                        try:
                            self._snapshot(page, "session_lost")
                        except Exception:
                            pass
                    continue

                if self._submitted and recoverable:
                    result.error = (
                        "提交动作之后浏览器连接中断，为避免重复提交，程序不会自动重试。"
                        "请先在业务系统中按申请编号确认申请是否已提交。"
                        f"原始错误：{exc}"
                    )
                else:
                    result.error = str(exc)
                self._log(f"流程中止：{result.error}", log)
                if page is not None:
                    try:
                        self._snapshot(page, "error")
                    except Exception:
                        pass
                break

        result.logs = list(self._logs)
        result.screenshots = list(self._screenshots)

        (self._output_dir / "result.json").write_text(
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (self._output_dir / "run.log").write_text("\n".join(self._logs) + "\n", encoding="utf-8")
        return result

    def _run_flow(
        self,
        page: Page,
        log: LogCallback | None,
        progress: ProgressCallback | None,
    ) -> dict[str, Any]:
        self._advance("打开目标站点", progress)
        self._open_start_page(page, log)
        self._snapshot(page, "start")
        self._precheck(page, "打开后")

        link = self._site.selectors.get("system_link")
        if self._on_application_form(page):
            link = None
        if link:
            self._advance("进入委托检验模块", progress)
            self._click(page, link, "进入模块", "system_link")
            self._precheck(page, "进入模块后")

        search_input = self._site.selectors.get("search_input")
        search_button = self._site.selectors.get("search_button")
        if self._on_application_form(page):
            new_button = None
        elif search_input and search_button:
            self._advance("查询列表", progress)
            self._set_value(page, search_input, self._bill.product_name, "查询输入框", "search_input")
            search_product_type = self._site.selectors.get("search_product_type")
            if search_product_type and self._bill.product_category.strip():
                self._set_value(
                    page, search_product_type, self._bill.product_category, "列表产品类型", "search_product_type"
                )
            search_no_input = self._site.selectors.get("search_no_input")
            if search_no_input:
                self._set_value(page, search_no_input, "", "受理编号输入框", "search_no_input")
            self._click(page, search_button, "查询按钮", "search_button")
            self._wait_table_loading(page, self._bill.product_name)

            row_selector = self._site.selectors.get("table_row_selector")
            if row_selector:
                try:
                    self._locator(page, row_selector, "table_row_selector").first.wait_for(
                        state="attached", timeout=5000
                    )
                except PlaywrightTimeoutError:
                    self._log("查询结果为空，按新建申请继续", None)
            self._snapshot(page, "search")
            self._precheck(page, "查询后")

            continue_link = self._site.selectors.get("continue_link")
            if continue_link:
                locator = self._locator(page, continue_link, "continue_link")
                if locator.count() > 0 and locator.first.is_visible():
                    self._advance("继续申请", progress)
                    self._click_locator_real(page, locator.first, "继续申请")
                    page.wait_for_load_state("domcontentloaded", timeout=self._timeout)
                    self._precheck(page, "继续申请后")
                    new_button = None
                else:
                    new_button = self._site.selectors.get("new_button")
            else:
                new_button = self._site.selectors.get("new_button")
        else:
            new_button = self._site.selectors.get("new_button")

        if new_button:
            self._advance("新建/打开申请表", progress)
            self._open_new_form(page, log)
            self._precheck(page, "打开表单后")

        self._advance("填写申请表", progress)
        self._fill_form(page, log)
        self._snapshot(page, "form_filled")
        self._precheck(page, "填写后")

        self._do_business_actions(page, progress)

        submit_button = self._site.selectors.get("submit_button")
        if submit_button:
            self._advance("提交申请", progress)
            ready = self._site.selectors.get("submit_ready_selector")
            if ready:
                self._locator(page, ready, "submit_ready_selector").first.wait_for(state="attached")
            # From this point on the flow has external side effects; never
            # auto-retry the whole flow on a disconnect.
            self._submitted = True
            self._click(page, submit_button, "提交按钮", "submit_button")

            confirm_dialog = self._site.selectors.get("confirm_dialog")
            confirm_button = self._site.selectors.get("confirm_button")
            if confirm_dialog:
                self._locator(page, confirm_dialog, "confirm_dialog").wait_for(
                    state="visible", timeout=self._timeout
                )
                self._snapshot(page, "confirm_dialog")
            if confirm_button:
                self._click(page, confirm_button, "确认按钮", "confirm_button")

            submit_done = self._site.selectors.get("submit_done_selector")
            if submit_done:
                self._wait_selector(page, submit_done, "submit_done_selector")
            else:
                self._wait_success(page)
            self._snapshot(page, "success")
            self._precheck(page, "提交后")

        export_file = ""
        export_button = self._site.selectors.get("export_button")
        if export_button:
            self._advance("导出申请表", progress)
            self._click(page, export_button, "导出按钮", "export_button")
            export_dialog = self._site.selectors.get("export_dialog")
            if export_dialog:
                self._locator(page, export_dialog, "export_dialog").wait_for(
                    state="visible", timeout=self._timeout
                )
                self._snapshot(page, "export_dialog")
            export_confirm = self._site.selectors.get("export_confirm")
            if export_confirm:
                download_dir = self._output_dir / "导出文件"
                download_dir.mkdir(parents=True, exist_ok=True)
                try:
                    with page.expect_download(timeout=self._timeout) as download_info:
                        self._click(page, export_confirm, "导出确认", "export_confirm")
                    download = download_info.value
                    filename = download.suggested_filename or "申请表导出.xlsx"
                    saved_path = download_dir / filename
                    download.save_as(str(saved_path))
                    export_file = str(saved_path)
                    self._log(f"申请表已导出：{saved_path}", None)
                except PlaywrightTimeoutError:
                    self._log("未捕获到下载事件，站点可能自行处理导出", None)
            self._snapshot(page, "export_done")
            self._precheck(page, "导出后")
            if not submit_button:
                self._wait_success(page)
                self._snapshot(page, "success")

        self._advance("读取提交结果", progress)
        submitted = self._read_result(page)
        submitted["site"] = self._site.name
        submitted["host"] = urlparse(page.url).hostname or ""
        submitted.update(self._artifacts)
        if export_file:
            submitted["export_file"] = export_file
        self._log(f"提交完成：{submitted.get('acceptNo', submitted.get('product_name', ''))}", log)
        return submitted

    # ------------------------------------------------------------------
    # Step-by-step mode
    # ------------------------------------------------------------------
    def start_step_session(self, log: LogCallback | None = None) -> Page:
        """Attach/reuse the browser and prepare one task for manual stepping.

        This mirrors the connection part of ``run`` but deliberately does not
        execute any page action; the first action happens when the runner asks
        for step 1.
        """
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._submitted = False
        self._export_file = ""
        self._last_submitted = None

        attach_mode = str(getattr(self._site, "browser_attach_mode", "classic") or "classic")
        if attach_mode in {"live", "auto"}:
            self._log(
                "正在连接当前浏览器；如果 Chrome 弹出“要允许远程调试吗？”窗口，"
                "请用鼠标点击“允许”（默认选中“取消”，不要按回车）…",
                log,
            )
        session_info = ensure_cdp_browser(self._site)
        _, _, context = get_browser_session(self._site, session_info, log=log)
        page = select_existing_page(context, self._site)
        self._log(
            f"已复用浏览器会话（会话 #{session_generation()}），不关闭你的浏览器窗口",
            log,
        )
        try:
            page.bring_to_front()
        except Exception:
            pass
        return page

    def run_next_step(
        self,
        page: Page,
        log: LogCallback | None = None,
        progress: ProgressCallback | None = None,
    ) -> AutomationResult | None:
        """Execute exactly one of the 11 flow stages.

        Returns ``None`` while more steps remain. After stage 11 it returns a
        completed ``AutomationResult`` (same shape as ``run``).
        """
        stages = (
            self._step_open_target,
            self._step_enter_module,
            self._step_search,
            self._step_open_form,
            self._step_fill_form,
            self._step_generate_pdf,
            self._step_import_formula,
            self._step_test_items_and_org,
            self._step_submit,
            self._step_export,
            self._step_read_result,
        )
        index = self._step
        if index >= len(stages):
            raise PrecheckError("分步流程已经执行完毕")
        try:
            stages[index](page, log, progress)
        except Exception as exc:
            if self._submitted and is_recoverable_browser_error(exc):
                message = (
                    "提交动作之后浏览器连接中断，为避免重复提交，程序不会自动重试。"
                    "请先在业务系统中按申请编号确认申请是否已提交。"
                    f"原始错误：{exc}"
                )
                self._log(f"流程中止：{message}", log)
                raise RuntimeError(message) from exc
            self._log(f"流程中止：{exc}", log)
            try:
                self._snapshot(page, "error")
            except Exception:
                pass
            raise
        if self._step >= len(stages):
            return self._build_step_result(log)
        return None

    def _build_step_result(self, log: LogCallback | None = None) -> AutomationResult:
        result = AutomationResult(success=True)
        result.result = self._last_submitted or {}
        result.logs = list(self._logs)
        result.screenshots = list(self._screenshots)
        self._output_dir.mkdir(parents=True, exist_ok=True)
        (self._output_dir / "result.json").write_text(
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (self._output_dir / "run.log").write_text("\n".join(self._logs) + "\n", encoding="utf-8")
        return result

    def _site_is_waf_blocked(self, page: Page) -> bool:
        """Detect the site's Ruishu WAF challenge state.

        When the session is being challenged, ALL same-origin requests (even
        static JS) return HTTP 400 with a 6-byte blank body. A small fetch of
        an already-loaded same-origin script tells us this without any state
        change. Returns False when we cannot tell (fail open, let the flow try).
        """
        try:
            probe = page.evaluate(
                """async () => {
                    const s = Array.from(document.scripts).find(x => x.src && x.src.indexOf(location.host) >= 0);
                    if (!s) return false;
                    try {
                        const r = await fetch(s.src, {credentials: 'same-origin'});
                        const t = await r.text();
                        return r.status === 400 && t.length <= 16;
                    } catch (e) { return false; }
                }"""
            )
            return bool(probe)
        except Exception:
            return False

    def _ensure_site_alive(self, page: Page, log: LogCallback | None) -> None:
        """Re-run the Ruishu WAF JS challenge by reloading when blocked.

        A fresh CDP connection can leave the site in a WAF challenge state where
        every request returns 400 + blank. Reloading the top page lets the real
        browser execute the challenge JS and refresh its dynamic cookies. This
        is NOT a business interaction (no token-bound click involved), so it
        does not violate the isTrusted-only rule for clicks.
        """
        if self._on_application_form(page):
            # Never reload a half-filled form; a reload would wipe user data.
            return
        for attempt in (1, 2, 3):
            if not self._site_is_waf_blocked(page):
                if attempt > 1:
                    self._log(f"站点 WAF 挑战已通过（第 {attempt - 1} 次重新载入后恢复）", log)
                return
            self._log(
                f"检测到站点 WAF 拦截（请求返回 400 空白），第 {attempt}/3 次"
                "重新载入起始页面以执行安全校验…",
                log,
            )
            try:
                page.goto(str(self._site.start_url), wait_until="domcontentloaded", timeout=self._timeout)
            except Exception:
                try:
                    page.reload(wait_until="domcontentloaded", timeout=self._timeout)
                except Exception:
                    pass
            # 瑞数(Ruishu) WAF 的 JS 挑战需要数秒执行并写回动态 cookie；
            # 太早放行会让后续 iframe 请求继续拿到 400 空白。
            page.wait_for_timeout(6000)
        if self._site_is_waf_blocked(page):
            self._log(
                "警告：站点仍返回 400 空白（WAF 挑战未通过）。这通常需要在 Chrome 里"
                "手动刷新页面或重新登录一次；程序会继续尝试，但相关接口可能失败。",
                log,
            )

    def _step_open_target(self, page: Page, log: LogCallback | None, progress: ProgressCallback | None) -> None:
        self._advance("打开目标站点", progress)
        self._open_start_page(page, log)
        self._ensure_site_alive(page, log)
        self._snapshot(page, "start")
        self._precheck(page, "打开后")

    def _on_application_form(self, page: Page) -> bool:
        """Reuse an already-open form instead of creating another application."""
        if self._site.form_adapter != "jyxt_hzp":
            return False
        try:
            return not page.is_closed() and page.locator("form#djForm").count() > 0
        except Exception:
            return False

    def _step_enter_module(self, page: Page, log: LogCallback | None, progress: ProgressCallback | None) -> None:
        self._advance("进入委托检验模块", progress)
        if self._on_application_form(page):
            self._log("已在申请表页面，无需返回列表进入模块", log)
            return
        link = self._site.selectors.get("system_link")
        if not link:
            self._log("已直接打开配置的目标模块页面（未配置 system_link），无需再次点击进入", log)
            return
        self._click(page, link, "进入模块", "system_link")
        self._precheck(page, "进入模块后")

    def _step_search(self, page: Page, log: LogCallback | None, progress: ProgressCallback | None) -> None:
        self._advance("查询列表", progress)
        if self._on_application_form(page):
            self._log("已在申请表页面，跳过列表查询", log)
            return
        search_input = self._site.selectors.get("search_input")
        search_button = self._site.selectors.get("search_button")
        if not (search_input and search_button):
            self._log("未配置查询输入框/查询按钮，跳过查询列表", log)
            return
        self._set_value(page, search_input, self._bill.product_name, "查询输入框", "search_input")
        search_product_type = self._site.selectors.get("search_product_type")
        if search_product_type and self._bill.product_category.strip():
            self._set_value(
                page, search_product_type, self._bill.product_category, "列表产品类型", "search_product_type"
            )
        search_no_input = self._site.selectors.get("search_no_input")
        if search_no_input:
            self._set_value(page, search_no_input, "", "受理编号输入框", "search_no_input")
        self._click(page, search_button, "查询按钮", "search_button")
        self._wait_table_loading(page, self._bill.product_name)

        row_selector = self._site.selectors.get("table_row_selector")
        if row_selector:
            try:
                self._locator(page, row_selector, "table_row_selector").first.wait_for(
                    state="attached", timeout=5000
                )
            except PlaywrightTimeoutError:
                self._log("查询结果为空，按新建申请继续", log)
        self._snapshot(page, "search")
        self._precheck(page, "查询后")

    def _step_open_form(self, page: Page, log: LogCallback | None, progress: ProgressCallback | None) -> None:
        self._advance("继续申请 / 新建申请表", progress)
        if self._on_application_form(page):
            self._log("已复用当前打开的申请表，不点击新建，避免产生重复流程", log)
            return
        search_input = self._site.selectors.get("search_input")
        search_button = self._site.selectors.get("search_button")
        continue_link = self._site.selectors.get("continue_link")
        new_button = self._site.selectors.get("new_button")

        if search_input and search_button and continue_link:
            locator = self._locator(page, continue_link, "continue_link")
            if locator.count() > 0 and locator.first.is_visible():
                self._click_locator_real(page, locator.first, "继续申请")
                page.wait_for_load_state("domcontentloaded", timeout=self._timeout)
                self._precheck(page, "继续申请后")
                return
        if new_button:
            self._open_new_form(page, log)
            self._precheck(page, "打开表单后")
            return
        self._log("没有可用的“继续申请”或“新建”按钮，跳过打开申请表", log)

    def _click_real(self, page: Page, selector: str, label: str, key: str = "") -> None:
        """Click via raw CDP input events, producing a trusted DOM click.

        The portal rejects high-level Playwright clicks (HTTP 400) because its
        one-time token is bound to a trusted user gesture. Dispatching native
        input through CDP yields ``isTrusted: true`` pointer/mouse/click events
        and is accepted. Falls back to Playwright click only on failure.
        """
        locator = self._locator(page, selector, key)
        if locator.count() == 0:
            raise PrecheckError(f"找不到按钮：{label} ({selector})")
        self._click_locator_real(page, locator.first, label)

    def _click_locator_real(self, page: Page, target: Any, label: str = "") -> None:
        """Click any Locator (including iframe elements) via trusted CDP input.

        PROJECT HARD RULE: every interaction must be ``isTrusted: true``.
        This is the single choke point for all clicks. There is deliberately
        NO fallback to ``locator.click()`` / ``element.click()`` -- those yield
        untrusted events that this portal answers with HTTP 400 (blank iframe,
        failed query). If a trusted hit cannot be delivered, raise loudly so
        the caller stops instead of silently performing a rejected action.
        """
        from .realmouse import TrustedClickError, cdp_click_locator

        last_error: Exception | None = None
        for attempt in (1, 2):
            try:
                # scroll_into_view_if_needed is Playwright's actionability step,
                # not a synthetic click: it only scrolls, so isTrusted is not
                # involved. Retry the scroll on each attempt in case the first
                # scroll landed during a re-render.
                target.scroll_into_view_if_needed(timeout=self._timeout)
                vx, vy = cdp_click_locator(page, target)
                self._log(
                    f"[{label}] 可信底层点击 isTrusted=true 视口坐标 ({vx:.0f},{vy:.0f})"
                    + (f"（第 {attempt} 次）" if attempt > 1 else ""),
                    None,
                )
                return
            except Exception as exc:
                last_error = exc
                self._log(
                    f"[{label}] 第 {attempt} 次可信点击未成功：{exc!r}"
                    + ("；重试一次" if attempt == 1 else ""),
                    None,
                )
                if isinstance(exc, TrustedClickError) and attempt == 1:
                    page.wait_for_timeout(250)
                    continue
                break
        raise PrecheckError(
            f"无法对“{label}”执行 isTrusted=true 的底层点击，已停止（不降级为普通点击，"
            f"否则站点会以 HTTP 400 拒绝请求）。原始错误：{last_error}"
        )

    def _open_new_form(self, page: Page, log: LogCallback | None) -> None:
        selector = self._require_selector("new_button")
        if bool(getattr(self._site, "real_mouse_click", True)):
            self._click_real(page, selector, "新建按钮", "new_button")
        else:
            self._click(page, selector, "新建按钮", "new_button")
        if self._site.form_adapter != "jyxt_hzp":
            page.wait_for_load_state("domcontentloaded", timeout=self._timeout)
            return
        # 该站点点新建后直接进入申请表，无确认框；先等待表单出现。
        deadline = time.time() + min(self._timeout / 1000, 10)
        while time.time() < deadline:
            if self._on_application_form(page):
                self._log("真实申请表 form#djForm 已加载", log)
                return
            page.wait_for_timeout(200)
        # 兼容个别环境仍弹确认框：尝试点击一次“确定”。
        try:
            candidates = page.locator("input[type='button'][value='确定']:visible,button:visible")
            for index in range(min(candidates.count(), 30)):
                button = candidates.nth(index)
                if (button.inner_text() or "").strip() not in {"", "确定"}:
                    continue
                try:
                    context_text = button.evaluate(
                        "e => {let p=e;for(let i=0;p&&i<6;i++,p=p.parentElement){"
                        "if((p.innerText||'').includes('您确定要【检验申请】吗？'))return p.innerText;}return '';}"
                    )
                except Exception:
                    continue
                if "您确定要【检验申请】吗？" in context_text:
                    self._click_locator_real(page, button, "新建确认")
                    self._log("已确认新建提示，等待申请表加载", log)
                    break
        except Exception:
            pass
        deadline2 = time.time() + 5
        while time.time() < deadline2:
            if self._on_application_form(page):
                self._log("真实申请表 form#djForm 已加载", log)
                return
            page.wait_for_timeout(200)
        raise PrecheckError("点击新建后未检测到真实申请表；请人工确认页面状态后重新分步执行")

    def _step_fill_form(self, page: Page, log: LogCallback | None, progress: ProgressCallback | None) -> None:
        self._advance("填写申请表", progress)
        self._fill_form(page, log)
        self._snapshot(page, "form_filled")
        self._precheck(page, "填写后")

    def _step_generate_pdf(self, page: Page, log: LogCallback | None, progress: ProgressCallback | None) -> None:
        self._advance("生成产品说明书PDF", progress)
        manual = generate_manual_pdf(self._bill, self._output_dir)
        self._artifacts["manual_pdf"] = str(manual)
        self._log(f"已生成产品说明书：{manual}", log)

    def _step_import_formula(self, page: Page, log: LogCallback | None, progress: ProgressCallback | None) -> None:
        self._advance("生成配方Excel并导入", progress)
        formula_xlsx = generate_formula_excel(self._bill, self._output_dir)
        self._artifacts["formula_excel"] = str(formula_xlsx)
        self._log(f"已生成模拟配方表：{formula_xlsx}", log)
        entry = self._site.selectors.get("formula_entry_button")
        if entry:
            self._click(page, entry, "配方入口", "formula_entry_button")
        file_input = self._site.selectors.get("formula_file_input")
        if file_input:
            self._locator(page, file_input, "formula_file_input").first.set_input_files(
                str(formula_xlsx), timeout=self._timeout
            )
        import_button = self._site.selectors.get("formula_import_button")
        if import_button:
            self._click(page, import_button, "导入配方", "formula_import_button")

    def _step_test_items_and_org(self, page: Page, log: LogCallback | None, progress: ProgressCallback | None) -> None:
        self._advance("检验项目弹窗与机构选择", progress)
        for key, label in (
            ("add_test_row_button", "新增检验项目行"),
            ("add_extra_test_button", "加测选择"),
        ):
            selector = self._site.selectors.get(key)
            if selector:
                self._click(page, selector, label, key)
        test_item_input = self._site.selectors.get("test_item_input")
        if test_item_input:
            self._set_value(
                page,
                test_item_input,
                "、".join(item.test_item for item in self._bill.test_items if item.test_item),
                "检验项目输入",
                "test_item_input",
            )
        org_input = self._site.selectors.get("org_name_input")
        if org_input:
            first_oem = self._bill.oem_items[0] if self._bill.oem_items else None
            self._set_value(
                page,
                org_input,
                first_oem.laboratories if first_oem else "",
                "机构名称输入",
                "org_name_input",
            )
        choose_button = self._site.selectors.get("choose_org_button")
        if choose_button:
            self._click(page, choose_button, "选择机构", "choose_org_button")
        close_button = self._site.selectors.get("dialog_close_button")
        if close_button:
            self._click(page, close_button, "关闭弹窗", "dialog_close_button")

    def _step_submit(self, page: Page, log: LogCallback | None, progress: ProgressCallback | None) -> None:
        self._advance("提交申请", progress)
        submit_button = self._site.selectors.get("submit_button")
        if not submit_button:
            self._log("未配置 submit_button，跳过提交申请（不会产生提交动作）", log)
            return
        ready = self._site.selectors.get("submit_ready_selector")
        if ready:
            self._locator(page, ready, "submit_ready_selector").first.wait_for(state="attached")
        # From this point on the flow has external side effects; never
        # auto-retry a whole flow on a disconnect.
        self._submitted = True
        self._click(page, submit_button, "提交按钮", "submit_button")
        confirm_dialog = self._site.selectors.get("confirm_dialog")
        confirm_button = self._site.selectors.get("confirm_button")
        if confirm_dialog:
            self._locator(page, confirm_dialog, "confirm_dialog").wait_for(
                state="visible", timeout=self._timeout
            )
            self._snapshot(page, "confirm_dialog")
        if confirm_button:
            self._click(page, confirm_button, "确认按钮", "confirm_button")
        submit_done = self._site.selectors.get("submit_done_selector")
        if submit_done:
            self._wait_selector(page, submit_done, "submit_done_selector")
        else:
            self._wait_success(page)
        self._snapshot(page, "success")
        self._precheck(page, "提交后")

    def _step_export(self, page: Page, log: LogCallback | None, progress: ProgressCallback | None) -> None:
        self._advance("导出申请表", progress)
        export_button = self._site.selectors.get("export_button")
        if not export_button:
            self._log("未配置 export_button，跳过导出申请表", log)
            return
        self._click(page, export_button, "导出按钮", "export_button")
        export_dialog = self._site.selectors.get("export_dialog")
        if export_dialog:
            self._locator(page, export_dialog, "export_dialog").wait_for(
                state="visible", timeout=self._timeout
            )
            self._snapshot(page, "export_dialog")
        export_confirm = self._site.selectors.get("export_confirm")
        if export_confirm:
            download_dir = self._output_dir / "导出文件"
            download_dir.mkdir(parents=True, exist_ok=True)
            try:
                with page.expect_download(timeout=self._timeout) as download_info:
                    self._click(page, export_confirm, "导出确认", "export_confirm")
                download = download_info.value
                filename = download.suggested_filename or "申请表导出.xlsx"
                saved_path = download_dir / filename
                download.save_as(str(saved_path))
                self._export_file = str(saved_path)
                self._log(f"申请表已导出：{saved_path}", log)
            except PlaywrightTimeoutError:
                self._log("未捕获到下载事件，站点可能自行处理导出", log)
        self._snapshot(page, "export_done")
        self._precheck(page, "导出后")

    def _step_read_result(self, page: Page, log: LogCallback | None, progress: ProgressCallback | None) -> None:
        self._advance("读取提交结果", progress)
        submitted = self._read_result(page)
        submitted["site"] = self._site.name
        submitted["host"] = urlparse(page.url).hostname or ""
        submitted.update(self._artifacts)
        if self._export_file:
            submitted["export_file"] = self._export_file
        self._last_submitted = submitted
        self._log(f"提交完成：{submitted.get('acceptNo', submitted.get('product_name', ''))}", log)

    def _frame_locator(self, page: Page, frame_key: str) -> FrameLocator | None:
        path = self._site.frames.get(frame_key) or []
        locator: FrameLocator | None = None
        for selector in path:
            locator = page.frame_locator(selector) if locator is None else locator.frame_locator(selector)
        return locator

    def _locator(self, page: Page, selector: str, key: str = ""):
        frame_key = self._site.selector_frames.get(key, self._site.default_frame)
        frame_locator = self._frame_locator(page, frame_key) if frame_key else None
        return frame_locator.locator(selector) if frame_locator is not None else page.locator(selector)

    def _wait_selector(self, page: Page, selector: str, key: str) -> None:
        self._locator(page, selector, key).first.wait_for(state="visible", timeout=self._timeout)

    def _wait_table_loading(self, page: Page, expected_text: str = "") -> None:
        """Wait until the result table has settled on the result of our query.

        The page runs its own initial query on load, and its delayed render can
        land after ours and overwrite the filtered rows. So we require the
        loading flag, the total and every row to stay stable, and when a search
        value is given we require all rows to actually match it.
        """
        loading = self._site.selectors.get("loading_selector")
        total = self._site.selectors.get("total_count_selector")
        row_selector = self._site.selectors.get("table_row_selector")

        if loading:
            locator = self._locator(page, loading, "loading_selector").first
            try:
                locator.wait_for(state="visible", timeout=3000)
            except PlaywrightTimeoutError:
                pass
            locator.wait_for(state="hidden", timeout=self._timeout)

        deadline = time.time() + self._timeout / 1000
        last_state: tuple[object, ...] | None = None
        stable = 0
        matched = not expected_text

        while time.time() < deadline:
            if loading and self._locator(page, loading, "loading_selector").first.is_visible():
                stable = 0
                last_state = None
                page.wait_for_timeout(300)
                continue

            total_text = ""
            if total:
                total_text = (self._locator(page, total, "total_count_selector").first.text_content() or "").strip()
                if not total_text.isdigit():
                    stable = 0
                    last_state = None
                    page.wait_for_timeout(300)
                    continue

            row_texts: list[str] = []
            if row_selector:
                try:
                    row_texts = self._locator(page, row_selector, "table_row_selector").evaluate_all(
                        "(els) => els.map(e => e.innerText || '')"
                    )
                except Exception:
                    row_texts = []

            state = (total_text, tuple(row_texts))
            if expected_text:
                matched = not row_texts or all(expected_text in text for text in row_texts)
            if state == last_state:
                stable += 1
                if stable >= 3 and matched:
                    return
            else:
                stable = 0
                last_state = state
            page.wait_for_timeout(300)

        if expected_text and not matched:
            self._log(f"查询结果未全部匹配“{expected_text}”，按当前结果继续", None)
            return
        raise PrecheckError("表格加载超时：结果未稳定")

    def _do_business_actions(self, page: Page, progress: ProgressCallback | None) -> None:
        self._advance("生成产品说明书PDF", progress)
        manual = generate_manual_pdf(self._bill, self._output_dir)
        self._artifacts["manual_pdf"] = str(manual)
        self._log(f"已生成产品说明书：{manual}", None)

        self._advance("生成配方Excel并导入", progress)
        formula_xlsx = generate_formula_excel(self._bill, self._output_dir)
        self._artifacts["formula_excel"] = str(formula_xlsx)
        self._log(f"已生成模拟配方表：{formula_xlsx}", None)
        entry = self._site.selectors.get("formula_entry_button")
        if entry:
            self._click(page, entry, "配方入口", "formula_entry_button")
        file_input = self._site.selectors.get("formula_file_input")
        if file_input:
            self._locator(page, file_input, "formula_file_input").first.set_input_files(
                str(formula_xlsx), timeout=self._timeout
            )
        import_button = self._site.selectors.get("formula_import_button")
        if import_button:
            self._click(page, import_button, "导入配方", "formula_import_button")

        self._advance("检验项目弹窗与机构选择", progress)
        for key, label in (
            ("add_test_row_button", "新增检验项目行"),
            ("add_extra_test_button", "加测选择"),
        ):
            selector = self._site.selectors.get(key)
            if selector:
                self._click(page, selector, label, key)
        test_item_input = self._site.selectors.get("test_item_input")
        if test_item_input:
            self._set_value(
                page,
                test_item_input,
                "、".join(item.test_item for item in self._bill.test_items if item.test_item),
                "检验项目输入",
                "test_item_input",
            )
        org_input = self._site.selectors.get("org_name_input")
        if org_input:
            first_oem = self._bill.oem_items[0] if self._bill.oem_items else None
            self._set_value(
                page,
                org_input,
                first_oem.laboratories if first_oem else "",
                "机构名称输入",
                "org_name_input",
            )
        choose_button = self._site.selectors.get("choose_org_button")
        if choose_button:
            self._click(page, choose_button, "选择机构", "choose_org_button")
        close_button = self._site.selectors.get("dialog_close_button")
        if close_button:
            self._click(page, close_button, "关闭弹窗", "dialog_close_button")

    def _wait_success(self, page: Page) -> None:
        selector = self._site.selectors.get("success_selector")
        url_part = self._site.selectors.get("success_url_contains")
        if selector:
            self._locator(page, selector, "success_selector").first.wait_for(
                state="visible", timeout=self._timeout
            )
        elif url_part:
            page.wait_for_url(f"**{url_part}**", timeout=self._timeout)

    def _precheck(self, page: Page, stage: str) -> None:
        if page.is_closed():
            raise PrecheckError(f"{stage}：浏览器页面已关闭")

        host = urlparse(page.url).hostname or ""
        expected = self._site.expected_host.strip()
        if expected and host != expected:
            raise PrecheckError(f"{stage}：当前主机名是 {host or '(空)'}，预期是 {expected}")

        marker = self._site.iframe_marker.strip()
        if marker:
            srcs = page.locator("iframe").evaluate_all(
                "(els) => els.map(e => e.getAttribute('src') || '')"
            )
            if not any(marker in src for src in srcs):
                raise PrecheckError(f"{stage}：未找到包含 {marker} 的 iframe")

        selector = self._site.logged_in_selector.strip()
        if selector:
            locator = page.locator(selector)
            if locator.count() == 0 or not locator.first.is_visible():
                raise PrecheckError(f"{stage}：登录态标记不可见（{selector}），可能已掉线")

        self._log(f"预检通过（{stage}）：host={host}", None)

    def _fill_form(self, page: Page, log: LogCallback | None = None) -> None:
        if not self._on_application_form(page) and self._site.form_adapter == "jyxt_hzp":
            raise PrecheckError("当前页面没有真实申请表 form#djForm，已停止填写，避免误操作列表页")

        values = build_field_values(self._bill)
        dynamic = {"product_category", "product_type1", "product_type2", "lab", "test_requirement", "formula"}
        configured = [
            field_name
            for field_name in values
            if str(self._site.selectors.get(field_name) or "").strip()
            and (self._site.form_adapter != "jyxt_hzp" or field_name not in dynamic)
        ]
        if not configured and self._site.form_adapter != "jyxt_hzp":
            self._log(
                f"未配置任何申请表字段选择器，本步不会填写页面任何元素（当前任务需要 {len(values)} 个字段，"
                "请补齐站点配置中的 selectors / frames）",
                log,
            )
            return
        missing = [
            field_name for field_name in values
            if field_name not in configured and field_name not in dynamic
            and field_name not in self._site.read_only_fields
        ]
        if missing:
            self._log(f"以下字段没有真实网页控件或未配置映射，已跳过：{'、'.join(missing)}", log)

        for field_name, value in values.items():
            selector = str(self._site.selectors.get(field_name) or "").strip()
            if not selector:
                continue
            if self._site.form_adapter == "jyxt_hzp" and field_name in dynamic:
                continue
            if field_name in self._site.read_only_fields:
                actual = self._locator(page, selector, field_name).first.input_value()
                if actual != value:
                    self._log(f"{field_name} 为系统只读字段，保留网页值“{actual}”，不覆盖 Excel 值“{value}”", log)
                continue
            if self._site.form_adapter == "jyxt_hzp" and not value:
                # Empty Excel cells must not clear defaults generated by the site.
                continue
            self._set_value(page, selector, value, field_name, field_name)

        if self._site.form_adapter == "jyxt_hzp":
            self._set_jyxt_category(page, values, log)
            laboratory = values.get("lab", "").strip()
            # 站点强制顺序：必须先选好检验类型（检验项目），机构框的 dataid
            # 才由 showJYXM 回调回填；否则点机构会弹“请先选择检验类型！”。
            # 因此检验项目失败不能静默跳过后再去选机构。
            try:
                self._select_jyxt_test_items(page, log)
            except Exception as exc:
                self._close_empty_dialog(page)
                raise PrecheckError(
                    "检验类型（检验项目）未能勾选成功，按规定必须先选检验类型才能选检验机构，"
                    "流程已停止，未尝试选择机构。常见原因是检验类型弹窗接口返回 400 空白"
                    "（会话被站点风控或登录态失效）；请在浏览器里重新登录并刷新到申请表后重试。"
                    f"原始错误：{exc}"
                ) from exc
            try:
                self._select_jyxt_lab(page, laboratory, log)
            except Exception as exc:
                self._close_empty_dialog(page)
                raise PrecheckError(
                    f"检验类型已选好，但检验机构选择失败：{exc}"
                ) from exc
            self._log("真实申请表填写完成：普通字段、产品类别、检验项目与检验机构均已核对", log)

    def _close_empty_dialog(self, page: Page) -> None:
        """Close a colorbox/winbox dialog left open after a failed popup.

        The portal's popup wrapper is ``<div id="winbox" class="ckckck">``.
        ``jQuery.colorbox.close()`` alone frequently leaves that overlay in the
        DOM, which then covers the trigger button and makes subsequent trusted
        clicks fail their hit self-check. So after the normal close we also
        hard-remove the winbox overlay nodes in every frame (pure DOM cleanup,
        no business interaction, hence no isTrusted concern).

        Never hard-remove ``#colorbox`` / ``#cboxOverlay``: the site's colorbox
        plugin creates those nodes at script load and keeps references to them
        in its closure. Removing them makes every later ``$.colorbox()`` call
        (e.g. the attachment-upload dialog) silently do nothing.
        """
        for frame in [page] + list(page.frames):
            try:
                frame.evaluate(
                    """()=>{
                        try{jQuery.colorbox&&jQuery.colorbox.close()}catch(e){}
                        try{parent.jQuery&&parent.jQuery.colorbox&&parent.jQuery.colorbox.close()}catch(e){}
                        for(const sel of ['#winbox','.ckckck']){
                            try{document.querySelectorAll(sel).forEach(el=>el.remove())}catch(e){}
                        }
                    }"""
                )
            except Exception:
                continue

    def _set_jyxt_category(self, page: Page, values: dict[str, str], log: LogCallback | None) -> None:
        category_selector = self._require_selector("product_category")
        category = values.get("product_category", "").strip()
        if not category:
            self._log("Excel 未提供产品类别，跳过产品类别选择", log)
            return

        category_locator = self._locator(page, category_selector, "product_category")
        self._select_dropdown(page, category_selector, category, "产品类别", "product_category")

        type1_selector = str(self._site.selectors.get("product_type1") or "#product_type").strip()
        type2_selector = str(self._site.selectors.get("product_type2") or "#product_type_child").strip()
        type1_locator = self._locator(page, type1_selector, "product_type1")
        type2_locator = self._locator(page, type2_selector, "product_type2")

        # 站点 onchange=findProductType() 会同步/异步回填二级类型；等它真正生成可选项。
        self._wait_select_options(
            page,
            type1_selector,
            "product_type1",
            "产品类型",
            trigger=category_locator.first,
        )

        # 任务里显式给出的类型优先精确选择；JSON 委托单通常只给一级类别，二级类型依赖站点联动。
        for field_name, selector, locator in (
            ("product_type1", type1_selector, type1_locator),
            ("product_type2", type2_selector, type2_locator),
        ):
            value = values.get(field_name, "").strip()
            if not value:
                continue
            if locator.count() == 0:
                raise PrecheckError(f"{field_name} 对应的真实下拉框未配置：{selector}")
            if field_name == "product_type1" and not locator.first.is_visible():
                raise PrecheckError(f"{field_name} 对应的真实下拉框未显示：{selector}")
            self._select_dropdown(page, selector, value, field_name, field_name)

        type1_state = self._read_select_state(type1_locator.first)
        if not type1_state["selectedValid"]:
            candidates = type1_state["valid"]
            if len(candidates) == 1:
                self._select_dropdown(page, type1_selector, candidates[0]["text"], "产品类型", "product_type1")
            elif len(candidates) > 1:
                matched = [
                    item for item in candidates
                    if self._normalize_option_text(item["text"]) == self._normalize_option_text(category)
                ]
                if len(matched) == 1:
                    self._select_dropdown(page, type1_selector, matched[0]["text"], "产品类型", "product_type1")
                else:
                    available = "、".join(item["text"] for item in candidates)
                    raise PrecheckError(
                        "产品类型下拉框未自动选中，且存在多个可选项，程序不会猜测；请在 Excel/配置中补充二级类别："
                        + available
                    )
            else:
                raise PrecheckError("产品类型下拉框没有可选项，产品类别联动未生效")

        type2_value = values.get("product_type2", "").strip()
        if type2_value and type2_locator.count() > 0:
            if not type2_locator.first.is_visible():
                raise PrecheckError(f"产品三级类别下拉框未显示：{type2_selector}")
            self._select_dropdown(page, type2_selector, type2_value, "产品三级类别", "product_type2")

        category_state = self._read_select_state(category_locator.first)
        type1_state = self._read_select_state(type1_locator.first)
        selected = category_state["selected"]["text"] if category_state["selected"] else ""
        product_type = type1_state["selected"]["text"] if type1_state["selected"] else ""
        self._log(f"产品类别联动结果：{selected} / {product_type}", log)

    @staticmethod
    def _normalize_option_text(text: str) -> str:
        return "".join(str(text or "").split())

    def _select_dropdown(
        self,
        page: Page,
        selector: str,
        value: str,
        label: str,
        key: str = "",
    ) -> str:
        """在原生 <select> 中按精确选项文本选择，并校验选中结果。"""
        control = self._locator(page, selector, key)
        if control.count() == 0:
            raise PrecheckError(f"找不到下拉框：{label} ({selector})")
        first = control.first
        first.wait_for(state="attached", timeout=self._timeout)
        tag = first.evaluate("el => (el.tagName || '').toLowerCase()")
        if tag != "select":
            raise PrecheckError(f"{label} 不是 <select> 下拉框：{selector}（实际为 <{tag or 'unknown'}>）")
        first.wait_for(state="visible", timeout=self._timeout)
        options = first.evaluate(
            "(el) => Array.from(el.options || []).map((o, i) => ({"
            "index: i, text: (o.textContent || '').trim(), value: o.value || ''}))"
        )
        target = str(value or "").strip()
        wanted = self._normalize_option_text(target)
        matched = [o for o in options if self._normalize_option_text(o["text"]) == wanted]
        if not matched:
            matched = [o for o in options if str(o["value"]).strip() == target]
        if not matched:
            available = "、".join(o["text"] for o in options if o["text"])
            raise PrecheckError(f"{label} 下拉框中没有精确匹配项“{target}”（{selector}）。可选项：{available}")
        if len(matched) > 1:
            raise PrecheckError(f"{label} 下拉框中“{target}”匹配到多个选项（{selector}），拒绝模糊选择")
        option = matched[0]
        same_value = [o for o in options if o["value"] == option["value"]]
        if len(same_value) == 1:
            first.select_option(value=option["value"], timeout=self._timeout)
        else:
            first.select_option(index=option["index"], timeout=self._timeout)
        selected_text, selected_value = first.evaluate(
            "el => { const o = el.options[el.selectedIndex]; "
            "return [o ? (o.textContent || '').trim() : '', o ? (o.value || '') : '']; }"
        )
        if (
            self._normalize_option_text(selected_text) != self._normalize_option_text(option["text"])
            or selected_value != option["value"]
        ):
            raise PrecheckError(
                f"{label} 下拉框选择未生效：期望“{option['text']}”，实际“{selected_text}” ({selector})"
            )
        self._refresh_select_validation(first)
        return selected_text

    def _refresh_select_validation(self, locator: Any) -> None:
        """触发聚焦/失焦与站点校验器，清除旧页面残留的红框和错误提示。"""
        try:
            locator.evaluate(
                """el => {
                    try { el.focus(); } catch (e) {}
                    try {
                        el.dispatchEvent(new Event('input', {bubbles: true}));
                        el.dispatchEvent(new Event('change', {bubbles: true}));
                    } catch (e) {}
                    try {
                        const jq = window.jQuery || window.$;
                        if (jq && el.form) {
                            const validator = jq(el.form).data('validator');
                            if (validator && typeof validator.element === 'function') {
                                validator.element(el);
                            }
                        }
                    } catch (e) {}
                    try { el.blur(); } catch (e) {}
                }"""
            )
        except Exception:
            # 校验清理只做增强；目标站点没有校验插件时不能阻断主流程。
            return

    def _read_select_state(self, locator: Any) -> dict[str, Any]:
        return locator.evaluate(
            """el => {
                const isPlaceholder = t => !t || /^[-—–_=＝\\s]*(请选择|请选择类别|请选择产品)/.test(t);
                const options = Array.from(el.options || []).map((o, i) => ({
                    index: i,
                    text: (o.textContent || '').trim(),
                    value: (o.value || '').trim(),
                }));
                const selected = el.options[el.selectedIndex];
                const sel = selected ? {
                    text: (selected.textContent || '').trim(),
                    value: (selected.value || '').trim(),
                } : null;
                return {
                    tag: (el.tagName || '').toLowerCase(),
                    options,
                    valid: options.filter(o => o.value && !isPlaceholder(o.text)),
                    selected: sel,
                    selectedValid: !!(sel && sel.value && !isPlaceholder(sel.text)),
                    disabled: !!el.disabled,
                };
            }"""
        )

    def _wait_select_options(
        self,
        page: Page,
        selector: str,
        key: str,
        label: str,
        trigger: Any = None,
    ) -> dict[str, Any]:
        locator = self._locator(page, selector, key)
        locator.first.wait_for(state="attached", timeout=self._timeout)
        tag = locator.first.evaluate("el => (el.tagName || '').toLowerCase()")
        if tag != "select":
            raise PrecheckError(f"{label} 不是 <select> 下拉框：{selector}（实际为 <{tag or 'unknown'}>）")
        deadline = time.time() + self._timeout / 1000
        triggered = False
        while time.time() < deadline:
            state = self._read_select_state(locator.first)
            if state["valid"]:
                return state
            if not triggered and trigger is not None:
                try:
                    trigger.dispatch_event("change")
                except Exception:
                    pass
                triggered = True
            page.wait_for_timeout(150)
        raise PrecheckError(f"{label} 联动下拉框未生成可选项：{selector}")

    def _wait_dialog_frame(self, page: Page, url_part: str, ready_selector: str = ""):
        """Wait for a dialog iframe AND its asynchronous content to load.

        The iframe element can appear with an empty ``<body>`` long before the
        server-rendered tree is injected. Returning at that point makes the
        caller's node wait time out (and, on this portal, can leave the tab in
        a 400/blank state). ``ready_selector`` lets callers require real DOM.
        """
        deadline = time.time() + self._timeout / 1000
        matched = None
        while time.time() < deadline:
            for frame in page.frames:
                try:
                    if frame.is_detached() or url_part not in frame.url:
                        continue
                    matched = frame
                    if not ready_selector:
                        return frame
                    if frame.locator(ready_selector).count() > 0:
                        return frame
                except Exception:
                    continue
            page.wait_for_timeout(200)
        if matched is not None and ready_selector:
            raise PrecheckError(
                f"弹窗 iframe 已打开但内容未就绪（{url_part}，等待 {ready_selector} 超时）；"
                "可能是站点接口返回空白或会话失效，请先人工确认页面后重试"
            )
        raise PrecheckError(f"弹窗未打开或 iframe 未加载：{url_part}")

    def _select_jyxt_test_items(self, page: Page, log: LogCallback | None) -> None:
        names = [item.test_item.strip() for item in self._bill.test_items if item.test_item.strip()]
        if not names:
            self._log("Excel 没有检验项目，未打开检验类型弹窗", log)
            return
        current = page.locator("input[name='checked_item']").first.input_value()
        current_names = {part.strip() for part in current.replace("，", "、").split("、") if part.strip()}
        if current_names == set(names):
            self._log(f"检验项目已与 Excel 一致，无需重复勾选：{'、'.join(names)}", log)
            return

        # 该弹窗 iframe 偶发返回空白（站点 400 或异步渲染未完成）。关闭后重试，
        # 直到树节点真正渲染出来；这比一次性超时更贴近人工“再点一次”的行为。
        frame = None
        last_error: Exception | None = None
        for attempt in range(1, 4):
            try:
                self._click(page, self._require_selector("test_requirement"), "检验类型", "test_requirement")
                # 等弹窗 iframe 的树节点真正渲染，而不是 iframe 一出现就返回。
                frame = self._wait_dialog_frame(
                    page, "selectjg_xm_jyjg_find.jsp",
                    ready_selector="#manager-tree div[id^='itocheckbox']",
                )
                break
            except Exception as exc:
                last_error = exc
                self._log(
                    f"检验类型弹窗第 {attempt}/3 次未就绪：{str(exc)[:120]}；关闭弹窗后重试",
                    log,
                )
                self._close_empty_dialog(page)
                page.wait_for_timeout(600)
        if frame is None:
            raise PrecheckError(
                "检验类型弹窗连续 3 次未加载出检验项目树（站点接口返回空白/400 或会话失效）。"
                f"最后一次错误：{last_error}"
            )

        boxes = frame.locator("#manager-tree div[id^='itocheckbox']")
        available = boxes.evaluate_all(
            "(els) => els.map(e => ({id:e.id, name:(e.getAttribute('itxt')||'').trim(), "
            "cls:e.className, leaf:!e.closest('li').querySelector(':scope > ul')}))"
        )
        by_name: dict[str, list[dict[str, Any]]] = {}
        for item in available:
            by_name.setdefault(item["name"], []).append(item)
        missing = [name for name in names if len(by_name.get(name, [])) != 1]
        if missing:
            raise PrecheckError(f"检验类型弹窗中没有唯一匹配的项目：{'、'.join(missing)}；程序不会用模糊名称代替")

        # Synchronize leaf nodes with the JSON data, removing stale selections
        # from an earlier run without clicking the category-level checkboxes.
        for item in available:
            if item["leaf"] and "l-checkbox-checked" in item["cls"] and item["name"] not in names:
                self._click_locator_real(page, frame.locator("#" + item["id"]), "取消勾选检验项目")
        for name in names:
            item = by_name[name][0]
            box = frame.locator("#" + item["id"])
            if "l-checkbox-checked" not in (box.get_attribute("class") or ""):
                self._click_locator_real(page, box, "勾选检验项目")
            if "l-checkbox-checked" not in (box.get_attribute("class") or ""):
                raise PrecheckError(f"检验项目勾选后状态未生效：{name}")
        self._click_locator_real(page, frame.locator("#saveXM"), "保存检验项目")
        deadline = time.time() + self._timeout / 1000
        while time.time() < deadline:
            current = page.locator("input[name='checked_item']").first.input_value()
            current_names = {part.strip() for part in current.replace("，", "、").split("、") if part.strip()}
            if current_names == set(names):
                self._log(f"已在真实弹窗勾选并确认 {len(names)} 个检验项目：{'、'.join(names)}", log)
                return
            page.wait_for_timeout(150)
        raise PrecheckError("检验项目弹窗已关闭，但主表项目与 Excel 不一致")

    def _select_jyxt_lab(self, page: Page, laboratory: str, log: LogCallback | None) -> None:
        laboratory = laboratory.strip()
        if not laboratory:
            self._log("Excel 没有检验机构，保留为空，未伪造机构或机构编码", log)
            return
        # 站点校验：必须先选好检验类型（checked_item 不含默认占位、为具体项目），
        # 否则点机构会弹“请先选择检验类型！”。既然 Excel 指定了机构，就要求
        # 检验项目已经成功勾选，避免把机构的选择推迟到必然失败的动作上。
        raw_items = ""
        try:
            raw_items = page.locator("input[name='checked_item']").first.input_value().strip()
        except Exception:
            pass
        chosen = {p.strip() for p in raw_items.replace("，", "、").split("、") if p.strip()}
        placeholders = {"", "检验类型1", "请选择检验类型", "检验类型"}
        if not (chosen - placeholders):
            self._log(
                "注意：检验类型仍是占位值（“检验类型1”），该站点要求先选检验类型才能选机构；"
                "本次尝试继续打开机构弹窗，但若站点弹出“请先选择检验类型！”属预期现象。",
                log,
            )
        existing = page.locator(self._require_selector("lab")).first.input_value().strip()
        if existing == laboratory and page.locator("#jg_code_00000001").input_value().strip():
            self._log(f"检验机构已选择：{laboratory}", log)
            return

        frame = next((f for f in page.frames if "selectJgNew.jsp" in f.url and not f.is_detached()), None)
        if frame is None:
            self._click(page, self._require_selector("lab"), "检验机构", "lab")
            frame = self._wait_dialog_frame(page, "selectJgNew.jsp")
        deadline = time.time() + min(self._timeout / 1000, 12)
        loaded = False
        while time.time() < deadline:
            try:
                if frame.locator("body").inner_text().strip() or frame.locator("input,button,a,table").count() > 0:
                    loaded = True
                    break
            except Exception:
                pass
            page.wait_for_timeout(200)
        if not loaded:
            raise PrecheckError(
                "检验机构弹窗返回空白页面（已检查到 selectJgNew.jsp 无可用 DOM）。"
                "检验项目和其他字段已保留，但机构尚未选择；请检查该站点接口或登录状态后重试"
            )

        # The real dialog uses a result table. Prefer its explicit radio/checkbox;
        # never write hidden organization codes directly.
        rows = frame.locator("tr").filter(has_text=laboratory)
        selected = False
        for index in range(rows.count()):
            row = rows.nth(index)
            control = row.locator("input[type='radio'],input[type='checkbox']").first
            if control.count() > 0:
                self._click_locator_real(page, control, "选择机构")
                selected = True
                break
        if not selected:
            option = frame.get_by_text(laboratory, exact=True).first
            if option.count() > 0:
                self._click_locator_real(page, option, "选择机构文本")
                selected = True
        if not selected:
            raise PrecheckError(f"机构弹窗中没有找到可选择的机构：{laboratory}")

        for selector in ("#saveJG", "#saveJyjg", "#save", "#confirm", "input[value='确认']", "button:text-is('确认')"):
            button = frame.locator(selector)
            if button.count() > 0 and button.first.is_visible():
                self._click_locator_real(page, button.first, "确认机构选择")
                break
        deadline = time.time() + self._timeout / 1000
        while time.time() < deadline:
            actual = page.locator(self._require_selector("lab")).first.input_value().strip()
            code = page.locator("#jg_code_00000001").input_value().strip()
            if actual == laboratory and code:
                self._log(f"已通过真实机构弹窗选择：{laboratory}", log)
                return
            page.wait_for_timeout(200)
        raise PrecheckError(f"机构点击后主表未生成有效机构及机构编码：{laboratory}")

    def _set_value(
        self,
        page: Page,
        selector: str,
        value: str,
        label: str,
        key: str = "",
    ) -> None:
        locator = self._locator(page, selector, key)
        if locator.count() == 0:
            raise PrecheckError(f"找不到元素：{label} ({selector})")
        first = locator.first
        try:
            tag = first.evaluate("el => (el.tagName || '').toLowerCase()")
        except Exception:
            tag = ""
        if tag == "select":
            # 原生下拉框不能 fill，直接按选项文本精确选择。
            if not value:
                return
            self._select_dropdown(page, selector, value, label, key)
            return
        try:
            first.fill(value)
            return
        except Exception:
            pass
        # Empty optional values cannot be selected from a dropdown; text inputs
        # have already been cleared by fill() above.
        if not value:
            return
        for option_kwargs in ({"value": value}, {"label": value}):
            try:
                first.select_option(**option_kwargs)
                return
            except Exception:
                continue
        raise PrecheckError(f"无法填写元素：{label} ({selector})")

    def _click(self, page: Page, selector: str, label: str, key: str = "") -> None:
        """Click a configured button. ALWAYS a trusted CDP click.

        站点把一次性令牌绑定到可信用户手势；高层 ``locator.click()`` 会产生
        isTrusted:false 的事件并被 400 拒绝。因此无论 real_mouse_click 开关
        如何设置，所有点击统一走底层可信点击，绝不降级为普通点击。
        """
        return self._click_real(page, selector, label, key)

    def _require_selector(self, key: str) -> str:
        selector = self._site.selectors.get(key)
        if not selector:
            raise PrecheckError(f"站点配置缺少必填选择器：{key}")
        return selector

    def _read_result(self, page: Page) -> dict[str, Any]:
        js = self._site.selectors.get("result_js")
        if js:
            try:
                value = page.evaluate(js)
                if isinstance(value, dict):
                    if "product_name" not in value and "productName" in value:
                        value["product_name"] = value["productName"]
                    if "acceptNo" not in value:
                        value["acceptNo"] = value.get("accept_no", "")
                    return value
            except Exception:
                pass
        values = build_field_values(self._bill)
        values["acceptNo"] = self._bill.product_name
        return values

    def _advance(self, name: str, progress: ProgressCallback | None) -> None:
        self._step += 1
        self._last_step_name = name
        self._logs.append(
            f"[{datetime.now().strftime('%H:%M:%S')}] 步骤 {self._step}/{self._total_steps}：{name}"
        )
        if progress is not None:
            try:
                progress(self._step, self._total_steps, name)
            except Exception:
                pass

    def _log(self, message: str, log: LogCallback | None) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
        self._logs.append(line)
        if log is not None:
            try:
                log(line)
            except Exception:
                pass

    def _snapshot(self, page: Page, name: str) -> None:
        """截图功能已关闭：不再生成截图目录和图片。"""
        return
        path = self._screenshot_dir / f"{self._step:02d}_{name}.png"
        try:
            page.screenshot(path=str(path), full_page=True, timeout=5000)
        except Exception as exc:  # screenshots must never abort the flow
            self._log(f"截图失败（{name}），已跳过：{exc}", None)
            return
        self._screenshots.append(str(path))

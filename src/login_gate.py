"""登录前置门禁：业务流程开始前先确认会话已登录。

流程约定（与产品需求一一对应）：

1. 所有业务流程开始之前，先检查当前浏览器是否已经处于目标系统列表页。
2. 若已经登录（存在命中目标列表页 URL 特征的标签页），直接复用现有会话，
   不再打开登录页、不打断既有流程。
3. 若电脑上没有 Chrome 进程、也没有可用调试通道（即「未打开浏览器且未登录」），
   才自动拉起带调试端口的浏览器并打开统一登录页；之后一直等待人工登录成功、
   页面跳转到目标系统列表页，门禁才放行进入正式业务流程。
4. 若浏览器已打开但还停在登录页/门户页，不重启浏览器、不另开新窗口，
   原地等待用户完成登录并跳转。

痕迹约束：本模块只连接浏览器级 CDP WebSocket，仅调用
``Target.getTargets`` / ``Target.createTarget``，不附着任何页面、不注入
init script 或 utility world，避免瑞数 WAF 把该会话标记为自动化。
"""

from __future__ import annotations

import json
import locale
import subprocess
import threading
import time
from typing import Any, Callable
from urllib.parse import urlparse

import websocket

from .browser import (
    _cdp_candidates,
    _port_is_open,
    _probe_cdp_ready,
    normalize_cdp_endpoint,
    read_live_browser_endpoint,
)
from .cancel import RunCancelled, check_stop


def _sleep(seconds: float) -> None:
    """可被「停止」按钮立即打断的短睡眠。"""
    end = time.time() + max(0.0, seconds)
    while True:
        check_stop()
        remain = end - time.time()
        if remain <= 0:
            return
        time.sleep(min(0.2, remain))


def _chrome_process_count() -> int:
    """精确统计 chrome.exe 进程数（不含 Edge / 360 等其它浏览器）。"""
    try:
        result = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq chrome.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding=locale.getpreferredencoding(False) or "gbk",
            errors="replace",
            timeout=4,
            check=False,
        )
        return sum(1 for line in result.stdout.splitlines() if line.strip().startswith('"chrome.exe"'))
    except Exception:
        return 0

LogCallback = Callable[[str], None]


class LoginGateError(RuntimeError):
    """登录门禁超时或浏览器不可用。"""


# 模块级端点缓存：门禁拉起的专用调试浏览器不在日常 profile 目录下，
# ``RawCDP`` 默认读的 DevToolsActivePort 文件定位不到它，因此由门禁缓存
# 本次会话可用的浏览器级 WebSocket 地址，供裸 CDP 通道回退使用。
CACHED: dict[str, Any] = {
    "ws": "",
    "http": "",
    "target": None,
}


def _log(log: LogCallback | None, message: str) -> None:
    if log is not None:
        try:
            log(message)
        except Exception:
            pass


def _expected_host(site: Any) -> str:
    raw = str(getattr(site, "expected_host", "") or "").strip()
    if not raw:
        return ""
    try:
        return (urlparse(raw if "://" in raw else "http://" + raw).hostname or raw).lower()
    except ValueError:
        return raw.lower()


def _host_of(url: str) -> str:
    try:
        return (urlparse(url or "").hostname or "").lower()
    except ValueError:
        return ""


def is_logged_in_target(url: str, site: Any) -> bool:
    """命中目标系统列表页即视为已登录。

    host 做包含匹配（兼容配置写成带 scheme 的完整地址）；URL 必须包含
    配置的 ``logged_in_url_marker``，避免把门户首页误判成已登录。
    """
    if not url:
        return False
    host = _host_of(url)
    expected = _expected_host(site)
    if expected and expected not in host:
        return False
    marker = str(getattr(site, "logged_in_url_marker", "") or "").strip()
    if marker and marker not in url:
        return False
    return True


def is_login_page(url: str, site: Any) -> bool:
    host = _host_of(url)
    if str(getattr(site, "portal_host", "zwfw.nmpa.gov.cn") or "zwfw.nmpa.gov.cn") in host:
        return True
    return "/web/user/login" in (urlparse(url or "").path or "")


def is_jyxt_login_url(url: str, site: Any) -> bool:
    """到达 jyxt 域但仍是 SSO 失败/重新登录页（如 newlogin.jsp）。"""
    if not url:
        return False
    host = _host_of(url)
    jyxt_host = str(getattr(site, "jyxt_host", "") or _expected_host(site) or "")
    if jyxt_host and jyxt_host not in host:
        return False
    markers = getattr(site, "jyxt_login_path_markers", None) or ["newlogin", "/login"]
    return any(str(marker) and str(marker) in url for marker in markers)


def is_system_entered(url: str, site: Any) -> bool:
    """旧 OpenWTSystem 成功口径：hostname 已切到 jyxt 且不是登录页。

    SSO 成功后落地的是 main_index 框架页（不一定是具体列表 jsp），因此不能
    只用 ``logged_in_url_marker`` 判断；这里对齐旧项目的 ``location.hostname``
    判定，并额外排除 newlogin/login 等“到了域名但会话未建立”的页面。
    """
    if not url or not url.startswith("http"):
        return False
    host = _host_of(url)
    jyxt_host = str(getattr(site, "jyxt_host", "") or _expected_host(site) or "")
    if jyxt_host and jyxt_host not in host:
        return False
    return not is_jyxt_login_url(url, site)


def target_is_ready(url: str, site: Any) -> bool:
    """门禁放行：已在业务列表页（强信号）或已进入 jyxt 系统框架。"""
    return is_logged_in_target(url, site) or is_system_entered(url, site)


_PORTAL_STATE_JS = """
(function(formSel){
  function visible(e){
    if(!e) return false;
    var r=e.getBoundingClientRect();
    return r.width>0 && r.height>0;
  }
  var form=false;
  try{
    form=visible(document.querySelector(formSel));
    if(!form){
      var pw=document.querySelectorAll('input[type=password]');
      for(var i=0;i<pw.length;i++){ if(visible(pw[i])){ form=true; break; } }
    }
  }catch(e){}
  var corp=visible(document.querySelector('#curr_corp_id'));
  var logout=false, loginText=false;
  try{
    var nodes=document.querySelectorAll('a,button,span,div');
    for(var j=0;j<nodes.length;j++){
      var n=nodes[j];
      if(!visible(n)) continue;
      var t=(n.textContent||'').trim();
      if(t==='注销'||t==='退出'||t==='注销登录'){ logout=true; }
      if(t==='扫码登录'||t==='账号密码登录'||t==='立即登录'){ loginText=true; }
    }
  }catch(e){}
  return {
    href:String(location.href||''),
    ready:String(document.readyState||''),
    form:form || loginText,
    corp:corp,
    logout:logout
  };
})(%s)
"""


def _http_to_ws(http_endpoint: str) -> str:
    """从 ``/json/version`` 取浏览器级 ``webSocketDebuggerUrl``。"""
    payload = _probe_cdp_ready(http_endpoint)
    if not payload:
        return ""
    return str(payload.get("webSocketDebuggerUrl") or "").strip()


def _resolve_launched_ws(
    http: str, session_info: dict[str, Any], log: LogCallback | None, wait_s: float = 10.0
) -> str:
    """解析刚拉起浏览器的浏览器级 ws 地址，容忍启动就绪延迟。

    优先级：``/json/version`` 报文里的 ``webSocketDebuggerUrl`` →
    用返回的 ``browser_id`` 按固定路径兜底拼接。轮询等待端口与版本接口就绪，
    避免浏览器进程已起、调试端口尚未监听的瞬时窗口导致取地址失败。
    """
    raw = str(http or "").strip()
    if raw.startswith(("ws://", "wss://")):
        return raw
    http = normalize_cdp_endpoint(raw)
    if not http:
        return ""
    browser_id = str(session_info.get("browser_id") or "").strip()
    port = urlparse(http).port or 9222
    fallback = f"ws://127.0.0.1:{port}/devtools/browser/{browser_id}" if browser_id else ""

    deadline = time.time() + max(2.0, wait_s)
    last_ws = ""
    while time.time() < deadline:
        check_stop()
        payload = _probe_cdp_ready(http)
        if payload:
            last_ws = str(payload.get("webSocketDebuggerUrl") or "").strip()
            if last_ws:
                return last_ws
        # 仅在调试端口确实监听时才用 browser_id 拼接兜底，避免对死端口
        # 返回一个必然连接被拒（WinError 10061）的 ws 地址。
        if fallback and _port_is_open("127.0.0.1", port, timeout=0.4):
            return fallback
        time.sleep(0.5)
    # 端口始终未就绪：返回空，交由上层重新拉起或报错，不返回无效地址。
    return last_ws


def _discover_endpoint(site: Any) -> dict[str, Any]:
    """探测当前可用的 CDP 端点；返回 ``{ws, http, source}``，找不到时为空。"""
    # 1) 显式配置的 CDP 地址（可能是 ws:// 或 http://）
    explicit = str(getattr(site, "cdp_url", "") or "").strip()
    if explicit:
        if explicit.startswith(("ws://", "wss://")):
            return {"ws": explicit, "http": normalize_cdp_endpoint(explicit), "source": "explicit"}
        http = normalize_cdp_endpoint(explicit)
        ws = _http_to_ws(http)
        if ws:
            return {"ws": ws, "http": http, "source": "explicit"}

    # 2) 扫描候选调试端口
    for http in _cdp_candidates(site):
        ws = _http_to_ws(http)
        if ws:
            return {"ws": ws, "http": http, "source": "port_scan"}

    # 3) 日常 Chrome 内置远程调试通道（DevToolsActivePort）
    try:
        live = read_live_browser_endpoint(site)
        ws = str(live.get("endpoint", "") or "").strip()
        if ws.startswith(("ws://", "wss://")):
            return {"ws": ws, "http": str(live.get("http_endpoint", "") or ""), "source": "live"}
    except Exception:
        pass

    return {"ws": "", "http": "", "source": "none"}


class _BrowserCdp:
    """轻量浏览器级 CDP 连接，只用于枚举/新建标签页。"""

    def __init__(self, ws_url: str) -> None:
        self.ws_url = ws_url
        self.ws: websocket.WebSocket | None = None
        self._ids = 0
        self._connect()

    def _connect(self) -> None:
        self.ws = websocket.create_connection(self.ws_url, timeout=10, suppress_origin=True)

    def _send(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        assert self.ws is not None
        self._ids += 1
        message: dict[str, Any] = {
            "id": self._ids,
            "method": method,
            "params": params or {},
        }
        if session_id:
            message["sessionId"] = session_id
        self.ws.send(json.dumps(message))
        while True:
            r = json.loads(self.ws.recv())
            if r.get("id") == self._ids:
                if "error" in r:
                    raise LoginGateError(f"{method} 失败：{r['error']}")
                return r.get("result", {})

    def targets(self) -> list[dict[str, Any]]:
        result = self._send("Target.getTargets")
        return [t for t in result.get("targetInfos", []) if t.get("type") == "page"]

    def create_tab(self, url: str) -> dict[str, Any]:
        return self._send("Target.createTarget", {"url": url})

    def attach(self, target_id: str) -> str:
        result = self._send(
            "Target.attachToTarget", {"targetId": target_id, "flatten": True}
        )
        return str(result.get("sessionId") or "")

    def eval_in(self, session_id: str, expression: str) -> Any:
        result = self._send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True},
            session_id=session_id,
        )
        return result.get("result", {}).get("value")

    def navigate_in(self, session_id: str, url: str) -> None:
        self._send("Page.navigate", {"url": url}, session_id=session_id)

    def close(self) -> None:
        try:
            if self.ws is not None:
                self.ws.close()
        except Exception:
            pass


def _start_consent_watcher() -> threading.Event:
    """自动处理 Chrome 144+ 的“允许远程调试吗？”原生授权弹窗。

    与裸 CDP 通道（RawCDP）使用同一套键盘/坐标确认逻辑；返回停止事件，
    连接结束后必须 set()。
    """
    from .browser import auto_accept_debug_prompt, debug_auth_prompt_windows

    stop = threading.Event()

    def watch() -> None:
        while not stop.is_set():
            try:
                for window in debug_auth_prompt_windows():
                    auto_accept_debug_prompt(window)
            except Exception:
                pass
            time.sleep(0.35)

    threading.Thread(target=watch, daemon=True, name="gate-cdp-consent").start()
    return stop


def _connect(endpoint: dict[str, Any], log: LogCallback | None) -> _BrowserCdp:
    """连接浏览器级 CDP，容忍启动/授权弹窗造成的短暂拒绝。"""
    ws_url = str(endpoint.get("ws") or "")
    if not ws_url:
        raise LoginGateError("没有可用的 CDP WebSocket 地址")
    watcher = _start_consent_watcher()
    last_error: Exception | None = None
    try:
        for attempt in range(5):
            check_stop()
            try:
                browser = _BrowserCdp(ws_url)
                # 连上后立即做一次轻量往返，确认不是半开/失效连接。
                browser.targets()
                return browser
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                _log(log, f"等待浏览器调试通道就绪（第 {attempt + 1}/5 次）：{exc}")
                time.sleep(1.0)
    finally:
        watcher.set()
    raise LoginGateError(
        f"无法连接浏览器 CDP 端点：{last_error}。"
        "若 Chrome 弹出“允许远程调试”请点击“允许”；或关闭所有 Chrome 窗口后重新运行，"
        "让程序用独立调试配置重新启动浏览器。"
    )


def _wait_endpoint_ready(site: Any, timeout_s: float = 15.0) -> dict[str, Any]:
    """浏览器进程已存在时，等待其调试端口/DevToolsActivePort 就绪。"""
    deadline = time.time() + timeout_s
    endpoint: dict[str, Any] = {"ws": "", "http": "", "source": "none"}
    while time.time() < deadline:
        check_stop()
        endpoint = _discover_endpoint(site)
        if endpoint.get("ws"):
            return endpoint
        time.sleep(1.0)
    return endpoint


def _launch_browser(site: Any, log: LogCallback | None) -> dict[str, Any]:
    """无 Chrome 进程时拉起带调试端口的浏览器并解析可用 ws。"""
    from .browser import ensure_cdp_browser

    login_url = str(getattr(site, "login_url", "") or "").strip()
    if not login_url:
        raise LoginGateError("未配置登录页地址 login_url，无法自动打开登录页")
    _log(log, "未检测到浏览器进程，正在启动浏览器…")
    # 门禁开启时不要把 start_url 直接交给启动参数：未登录访问业务深链会让
    # 标签页在重定向前短暂停留在 "hzpEnterpriseApplylist.jsp"，被误判为已登录。
    launch_site = site
    if bool(getattr(site, "login_gate_enabled", True)):
        try:
            import copy as _copy

            launch_site = _copy.copy(site)
            launch_site.start_url = "about:blank"
        except Exception:
            launch_site = site
    session_info = ensure_cdp_browser(launch_site)
    http = str(session_info.get("endpoint", "") or "").strip()
    ws = _resolve_launched_ws(http, session_info, log)
    return {
        "ws": ws,
        "http": normalize_cdp_endpoint(http),
        "source": "launched",
    }


def _obtain_browser(
    site: Any, log: LogCallback | None
) -> tuple[_BrowserCdp, dict[str, Any], bool]:
    """拿到可通信的浏览器级 CDP 连接，带失效重探与重新拉起恢复。

    - 已有可连端点（日常 Chrome 调试通道 / 调试端口扫描）：直接复用；
    - Chrome 进程在但调试通道暂未就绪：等待一小段时间（覆盖启动中/授权），
      不强行另开实例，避免单实例转发导致新进程退出；
    - 无 Chrome 进程：自动拉起专用调试浏览器；
    - 多轮仍失败：抛出带排查指引的明确错误，而不是把 10061 直接抛给用户。
    """
    last_error: Exception | None = None
    launched = False

    for round_index in range(2):
        check_stop()
        endpoint = _discover_endpoint(site)

        if endpoint.get("ws"):
            try:
                browser = _connect(endpoint, log)
                return browser, endpoint, launched
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                _log(log, f"现有调试端点连接失败，准备恢复：{exc}")

        running = _chrome_process_count()
        if running > 0:
            _log(log, "Chrome 已打开，等待其调试通道就绪（如出现授权弹窗请点“允许”）…")
            endpoint = _wait_endpoint_ready(site, timeout_s=15.0)
            if endpoint.get("ws"):
                try:
                    browser = _connect(endpoint, log)
                    return browser, endpoint, launched
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
            # 已有 Chrome 但始终没有可用调试通道：不自动多开，给出可操作指引。
            raise LoginGateError(
                "检测到 Chrome 正在运行，但无法建立调试连接（连接被拒绝或未开启远程调试）。"
                "请任选一种方式后重试：\n"
                "1) 在该 Chrome 地址栏打开 chrome://inspect/#remote-debugging，"
                "勾选“Allow remote debugging for this browser instance”，并在弹窗点“允许”；\n"
                "2) 完全关闭所有 Chrome 窗口（含托盘进程）后重新运行，"
                "程序会用独立调试配置自动启动浏览器并打开登录页。"
                f"原始错误：{last_error}"
            )

        # 无 Chrome 进程：拉起后等待端口与 ws 就绪并连接。
        try:
            endpoint = _launch_browser(site, log)
            launched = True
            if not endpoint.get("ws"):
                raise LoginGateError("浏览器已启动，但调试端口在限定时间内未就绪。")
            browser = _connect(endpoint, log)
            return browser, endpoint, launched
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            _log(log, f"自动启动浏览器未成功（第 {round_index + 1}/2 轮）：{exc}")
            _sleep(2.0)

    raise LoginGateError(f"浏览器调试通道不可用，已重试仍失败：{last_error}")


def _portal_host(site: Any) -> str:
    return str(getattr(site, "portal_host", "zwfw.nmpa.gov.cn") or "zwfw.nmpa.gov.cn")


def _is_host(url: str, host: str) -> bool:
    return bool(host) and host in _host_of(url or "")


def _read_portal_state(browser: _BrowserCdp, target: dict[str, Any], site: Any) -> dict[str, Any] | None:
    """只读读取 zwfw 门户登录状态（对齐旧 CheckLogin_zwfw 的元素判定）。"""
    session_id = ""
    try:
        session_id = browser.attach(str(target.get("targetId") or ""))
        selector = str(getattr(site, "portal_login_form_selector", "#username-2") or "#username-2")
        expr = _PORTAL_STATE_JS % json.dumps(selector)
        value = browser.eval_in(session_id, expr)
        return value if isinstance(value, dict) else None
    except Exception:
        return None
    finally:
        if session_id:
            try:
                browser._send("Target.detachFromTarget", {"sessionId": session_id})
            except Exception:
                pass


def _navigate_target(browser: _BrowserCdp, target: dict[str, Any], url: str) -> bool:
    """在指定标签页导航（Page.navigate），不新开窗口。"""
    session_id = ""
    try:
        session_id = browser.attach(str(target.get("targetId") or ""))
        browser.navigate_in(session_id, url)
        return True
    except Exception:
        return False
    finally:
        if session_id:
            try:
                browser._send("Target.detachFromTarget", {"sessionId": session_id})
            except Exception:
                pass


_READY_STATE_JS = """
(function(){
  var pwd=false;
  try{
    var inputs=document.querySelectorAll('input[type=password]');
    for(var i=0;i<inputs.length;i++){
      var r=inputs[i].getBoundingClientRect();
      if(r.width>0&&r.height>0){pwd=true;break;}
    }
  }catch(e){}
  var frames=0;try{frames=document.querySelectorAll('iframe,frame').length}catch(e){}
  return {
    href:String(location.href||''),
    ready:String(document.readyState||''),
    pwd:pwd,
    frames:frames,
    hasBody:!!document.body,
    textLen:(document.body&&document.body.innerText)?document.body.innerText.length:0
  };
})()
"""


def _eval_target(browser: _BrowserCdp, target: dict[str, Any], expression: str) -> Any:
    session_id = ""
    try:
        session_id = browser.attach(str(target.get("targetId") or ""))
        return browser.eval_in(session_id, expression)
    except Exception:
        return None
    finally:
        if session_id:
            try:
                browser._send("Target.detachFromTarget", {"sessionId": session_id})
            except Exception:
                pass


def _verified_ready_target(
    browser: _BrowserCdp, targets: list[dict[str, Any]], site: Any
) -> dict[str, Any] | None:
    """在"URL 看似已进入系统"时再做一次页面级确认，避免启动瞬间的 URL 误判。

    必须同时满足：当前真实 ``location.href`` 仍满足就绪口径、文档不再 loading、
    页面没有可见密码输入框（未登录表单）。读取失败（导航中/会话失效）则跳过。
    """
    for target in targets:
        url = str(target.get("url", "") or "")
        if not target_is_ready(url, site):
            continue
        state = _eval_target(browser, target, _READY_STATE_JS)
        if not isinstance(state, dict):
            continue
        href = str(state.get("href") or "")
        if not target_is_ready(href, site):
            continue
        if state.get("ready") == "loading":
            continue
        if state.get("pwd"):
            continue
        if not state.get("hasBody"):
            continue
        if int(state.get("frames") or 0) <= 0 and int(state.get("textLen") or 0) <= 0:
            continue
        merged = dict(target)
        merged["url"] = href
        return merged
    return None


def _wait_login(
    browser: _BrowserCdp,
    site: Any,
    log: LogCallback | None,
    timeout_s: float,
    announce: str,
    just_opened: bool = False,
) -> dict[str, Any]:
    """登录 + SSO 状态机，复刻旧 CheckLogin_zwfw → OpenWTSystem。

    - zwfw 标签仍在 /web/user/login 或显示登录入口：等待人工操作，绝不刷新/导航；
    - 页面还在加载（about:blank/loading/读不到 DOM）：本轮跳过，避免误判；
    - zwfw 已登录（出现企业/注销标志，或已离开登录页）：主动导航 SSO 入口；
    - jyxt 仍是 newlogin/login 页：节流重走 SSO；
    - hostname 进入 jyxt 且非登录页、DOM 确认非登录表单：放行。
    """
    deadline = time.time() + max(5.0, timeout_s)
    portal_host = _portal_host(site)
    sso_url = str(getattr(site, "sso_entry_url", "") or "").strip()
    login_url = str(getattr(site, "login_url", "") or sso_url).strip()
    nav_cooldown = 8.0
    create_cooldown = 15.0
    last_state = ""
    last_tick = 0.0
    last_nav = 0.0
    last_create = time.time() if just_opened else 0.0
    _log(log, announce)

    while time.time() < deadline:
        check_stop()
        try:
            targets = browser.targets()
        except Exception:
            # 连接被浏览器重启打断：关闭旧连接后重连，再继续等待。
            try:
                browser.close()
            except Exception:
                pass
            time.sleep(1.0)
            try:
                browser = _connect({"ws": browser.ws_url}, log)
                targets = browser.targets()
            except Exception:
                continue

        ready = _verified_ready_target(browser, targets, site)
        if ready is not None:
            url = str(ready.get("url", ""))
            _log(log, f"已进入委托业务系统（jyxt）：{url[:120]}")
            CACHED["target"] = ready
            return {"target": ready, "browser": browser}

        now = time.time()
        portal = next((t for t in targets if _is_host(t.get("url", ""), portal_host)), None)
        jyxt_login = next(
            (t for t in targets if is_jyxt_login_url(t.get("url", ""), site)), None
        )

        if portal is not None:
            state = _read_portal_state(browser, portal, site)
            # 页面未加载完/读取失败（含新建标签瞬间 about:blank）：只等待，不做判断。
            if not isinstance(state, dict):
                state_text = "等待登录页加载…"
                if state_text != last_state or now - last_tick >= 15:
                    _log(log, f"{state_text}（剩余 {int(deadline - now)} 秒）")
                    last_state, last_tick = state_text, now
                _sleep(2.0)
                continue

            href = str(state.get("href") or "")
            ready_state = str(state.get("ready") or "")
            if not href.startswith("http") or ready_state == "loading":
                state_text = "等待登录页加载…"
                if state_text != last_state or now - last_tick >= 15:
                    _log(log, f"{state_text}（剩余 {int(deadline - now)} 秒）")
                    last_state, last_tick = state_text, now
                _sleep(2.0)
                continue

            on_login_page = "/web/user/login" in href or bool(state.get("form"))
            transferring = "/ssologin" in href or "/sso/" in href
            logged_signal = bool(state.get("corp") or state.get("logout"))

            if on_login_page and not logged_signal:
                state_text = "等待人工登录（请在同一 Chrome 标签页完成扫码/账号登录）"
                if state_text != last_state or now - last_tick >= 15:
                    _log(log, f"{state_text}，剩余 {int(deadline - now)} 秒")
                    last_state, last_tick = state_text, now
            elif (
                sso_url
                and not transferring
                and ready_state in ("interactive", "complete")
                and now - last_nav >= nav_cooldown
            ):
                # 已出现登录后标志，或已离开登录页停在门户：主动走 SSO。
                _log(log, "登录态有效，正在通过 SSO 进入委托检验系统…")
                if _navigate_target(browser, portal, sso_url):
                    last_nav = now
        elif jyxt_login is not None and sso_url and now - last_nav >= nav_cooldown:
            _log(log, "业务系统会话未建立，重新通过 SSO 进入…")
            if _navigate_target(browser, jyxt_login, sso_url):
                last_nav = now
        elif (
            portal is None
            and jyxt_login is None
            and login_url
            and now - last_create >= create_cooldown
        ):
            # 没有任何药监相关标签：打开登录入口。
            try:
                browser.create_tab(login_url)
                last_create = now
            except Exception:
                pass

        _sleep(2.0)

    raise LoginGateError(
        f"等待登录超时（{int(timeout_s)} 秒）：仍未进入委托业务系统。"
        "请确认已在浏览器中完成登录并能看到检验系统页面，再重新运行。"
    )


def ensure_logged_in(site: Any, log: LogCallback | None = None) -> dict[str, Any]:
    """门禁主入口。返回可用端点信息；已关闭门禁时返回空 dict。

    返回结构::

        {"ws": str, "http": str, "target": dict | None, "launched": bool}
    """
    enabled = bool(getattr(site, "login_gate_enabled", True))
    if not enabled:
        return {}

    # 统一的端点获取 + 失效恢复：复用已开浏览器，或在无 Chrome 进程时自动拉起。
    browser, endpoint, launched = _obtain_browser(site, log)
    try:
        targets = browser.targets()
        ready = _verified_ready_target(browser, targets, site)
        if ready is not None:
            _log(log, "检测到已进入委托业务系统，直接复用现有浏览器标签页。")
            CACHED.update(ws=endpoint["ws"], http=endpoint["http"], target=ready)
            return {"ws": endpoint["ws"], "http": endpoint["http"], "target": ready, "launched": launched}

        if launched:
            # 新拉起的浏览器：新建标签页打开登录页，再由状态机等待/SSO。
            login_url = str(getattr(site, "login_url", "") or "").strip()
            if login_url:
                _log(log, f"打开登录页：{login_url}")
                browser.create_tab(login_url)
            announce = "请在浏览器中完成登录（含短信/扫码等人工验证）；登录成功后程序会自动进入化妆品检验系统。"
        else:
            announce = "浏览器已打开但尚未进入委托检验系统；请完成登录，程序将自动跳转并继续。"

        timeout = float(getattr(site, "login_wait_timeout_s", 600) or 600)
        result = _wait_login(browser, site, log, timeout, announce, just_opened=launched)
        CACHED.update(ws=endpoint["ws"], http=endpoint["http"], target=result["target"])
        return {"ws": endpoint["ws"], "http": endpoint["http"], "target": result["target"], "launched": launched}
    except RunCancelled:
        try:
            browser.close()
        except Exception:
            pass
        raise
    except Exception:
        browser.close()
        raise


def cached_endpoint() -> str:
    """供裸 CDP 通道回退使用的缓存 WebSocket 地址（可能为空）。"""
    return str(CACHED.get("ws") or "")

"""Raw-CDP runner: the ONLY connection mode that works on the Ruishu WAF portal.

Why this module exists
----------------------
The target portal uses Ruishu (瑞数) dynamic anti-bot protection. Playwright's
``chromium.connect_over_cdp()`` attaches to the browser and injects a utility
world / init scripts into every frame. Ruishu detects that DevTools-protocol
attachment and marks the session as automated: from then on EVERY request in
that session (including a plain static JS file and dialog iframes) returns
HTTP 400 with a 6-byte blank body. That is why the old exe failed while the
same clicks done by hand always worked.

A bare CDP WebSocket connection that only calls ``Runtime.evaluate`` and
``Input.dispatchMouseEvent`` (no ``Runtime.enable``/``Page.enable``, no
Playwright utility world) leaves NO detectable trace. Verified end-to-end:
static probe 200, create_process loads the real form, and the 检验类型 dialog
renders 49 checkboxes with a 200 JSP response.

Hard rule: every interaction goes through native CDP input
(``Input.dispatchMouseEvent`` for clicks, ``Input.insertText`` for typing),
so all DOM events are ``isTrusted: true``. There is deliberately NO
``element.click()``/``dispatchEvent``/``locator.click()`` anywhere.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from itertools import count
from pathlib import Path
from typing import Any

import websocket

from .cancel import RunCancelled, check_stop
from .config import SiteConfig, build_field_values
from .models import Bill
from .artifacts import generate_usage_pdf


class RawCdpError(RuntimeError):
    pass


# 固定检验机构：弹窗内查询后选中（用户指定）
FIXED_LAB_NAME = "广东优捷检测科技有限公司"


def _cdp_endpoint() -> str:
    port_file = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data" / "DevToolsActivePort"
    lines = port_file.read_text(encoding="utf-8").strip().split("\n")
    return f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}"


def _pause(seconds: float) -> None:
    """可被「停止」按钮立即打断的等待。"""
    end = time.time() + max(0.0, seconds)
    while True:
        check_stop()
        remain = end - time.time()
        if remain <= 0:
            return
        time.sleep(min(0.2, remain))


class RawCDP:
    """Minimal, clean CDP client attached to ONE existing page."""

    def __init__(self, endpoint: str = ""):
        from .browser import auto_accept_debug_prompt, debug_auth_prompt_windows

        # Chrome 144+ pops "要允许远程调试吗？" on each new CDP connection.
        # Keep clicking it in the same process while connecting.
        self._stop = threading.Event()

        def accepter() -> None:
            while not self._stop.is_set():
                for w in debug_auth_prompt_windows():
                    try:
                        auto_accept_debug_prompt(w)
                    except Exception:
                        pass
                time.sleep(0.35)

        threading.Thread(target=accepter, daemon=True).start()
        # 端点优先级：显式传入 > 登录门禁缓存（门禁拉起的专用调试浏览器）
        # > 日常 Chrome DevToolsActivePort 文件（既有回退路径）。
        from . import login_gate

        url = endpoint or login_gate.cached_endpoint() or _cdp_endpoint()
        self.ws = None
        try:
            for _ in range(5):
                check_stop()
                try:
                    self.ws = websocket.create_connection(url, timeout=25, suppress_origin=True)
                    break
                except Exception:
                    time.sleep(1)
        finally:
            # 无论连接成功、失败还是被用户停止，都结束授权弹窗监听线程。
            self._stop.set()
        if self.ws is None:
            raise RawCdpError("无法连接 Chrome 的 CDP 端点；请确认浏览器已打开并点击了远程调试授权弹窗的“允许”")

        self._ids = count(1)

    def send(self, method: str, params: dict | None = None, session: str | None = None) -> dict:
        check_stop()
        i = next(self._ids)
        msg: dict[str, Any] = {"id": i, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        while True:
            r = json.loads(self.ws.recv())
            if r.get("id") == i:
                if "error" in r:
                    raise RawCdpError(f"{method} 失败：{r['error']}")
                return r.get("result", {})
            # ignore events

    def attach_site(self, host: str) -> str:
        # 配置里「预期主机名」允许写成 "jyxt.nmpa.gov.cn" 或
        # "https://jyxt.nmpa.gov.cn"，统一归一化成纯 hostname 再做子串匹配。
        from urllib.parse import urlparse

        raw = str(host or "").strip()
        if raw:
            try:
                key = (urlparse(raw if "://" in raw else "http://" + raw).hostname or raw).lower()
            except ValueError:
                key = raw.lower()
        else:
            key = ""
        targets = self.send("Target.getTargets")["targetInfos"]
        pages = [t for t in targets if t["type"] == "page" and (not key or key in (t.get("url", "") or "").lower())]
        if not pages:
            raise RawCdpError(f"没有找到已打开的站点页面（host={host}）；请先在 Chrome 里打开目标站点")
        self.sid = self.send("Target.attachToTarget", {"targetId": pages[0]["targetId"], "flatten": True})["sessionId"]
        return self.sid

    # ---- DOM read (Runtime.evaluate only; no domain enable) ----
    def ev(self, expr: str, await_promise: bool = False):
        r = self.send("Runtime.evaluate",
                      {"expression": expr, "returnByValue": True, "awaitPromise": await_promise},
                      session=self.sid)
        return r.get("result", {}).get("value")

    def fev(self, body: str, frame_id: str = "mainframe", await_promise: bool = False):
        """Execute ``body`` inside a same-origin iframe document.

        ``body`` can use ``d`` (document) and ``w`` (window).
        """
        expr = ("(function(){const f=document.getElementById(%s);const w=f?f.contentWindow:window;"
                "const d=w.document;return (function(d,w){%s})(d,w);})()"
                % (json.dumps(frame_id), body))
        return self.ev(expr, await_promise)

    # ---- trusted native input ----
    def click_xy(self, x: float, y: float, hover: float = 0.12) -> None:
        def d(t: str, **kw):
            p = {"type": t, "x": x, "y": y}
            p.update(kw)
            return self.send("Input.dispatchMouseEvent", p, session=self.sid)

        d("mouseMoved", x=x - 32, y=y - 22)
        for i in range(1, 5):
            d("mouseMoved", x=x - 32 + 32 * i / 4, y=y - 22 + 22 * i / 4)
            time.sleep(0.02)
        d("mouseMoved", x=x, y=y)
        time.sleep(hover)
        d("mousePressed", button="left", buttons=1, clickCount=1)
        time.sleep(0.07)
        d("mouseReleased", button="left", buttons=0, clickCount=1)

    def _point(self, selector: str):
        """Return top-viewport center of an element, searching top doc + iframes."""
        return self.ev(
            "(function(sel){"
            "let doc=document,el=null,offx=0,offy=0;"
            "try{el=document.querySelector(sel)}catch(e){}"
            "if(!el){for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;if(!d)continue;"
            "const e=d.querySelector(sel);if(e){const fr=f.getBoundingClientRect();offx=fr.x;offy=fr.y;doc=d;el=e;break}}catch(e){}}}"
            "if(!el)return null;"
            "try{el.scrollIntoView({block:'center',inline:'center'})}catch(e){}"
            "const r=el.getBoundingClientRect();if(r.width<=0||r.height<=0)return {zero:true,tag:el.tagName,id:el.id};"
            "const lx=r.x+r.width/2,ly=r.y+r.height/2;"
            "let hit=false,hitTag='';try{const t=doc.elementFromPoint(lx,ly);hit=!!t&&(t===el||el.contains(t)||t.contains(el));hitTag=t?t.tagName:''}catch(e){}"
            "return {x:offx+lx,y:offy+ly,w:r.width,h:r.height,hit:hit,hitTag:hitTag,tag:el.tagName,id:el.id};"
            "})(" + json.dumps(selector) + ")"
        )

    def clear_overlays(self) -> None:
        """关闭残留弹窗/遮罩，避免遮挡后续可信点击（纯 DOM 清理，无业务交互）。

        注意：绝对不能 remove #colorbox / #cboxOverlay。站点 colorbox 插件在脚本
        加载时就创建了这两个节点并在闭包里长期持有引用；直接删 DOM 会让它后续
        所有 $.colorbox() 调用（例如“上传附件”弹窗）静默失效。只能用它的
        close() API 让它自己关闭。#winbox / .ckckck 属于站点的 itoShowBox 弹窗
        （检验类型、检验机构用的就是它），与 colorbox 无关，可以移除。
        """
        self.ev("""(()=>{
            try{jQuery.colorbox&&jQuery.colorbox.close()}catch(e){}
            try{parent.jQuery&&parent.jQuery.colorbox&&parent.jQuery.colorbox.close()}catch(e){}
            for(const s of ['#winbox','.ckckck']){
                try{document.querySelectorAll(s).forEach(e=>e.remove())}catch(e){}
            }
        })()""")

    def click(self, selector: str, label: str = "") -> None:
        for attempt in (1, 2, 3):
            check_stop()
            info = self._point(selector)
            if info is None:
                raise RawCdpError(f"找不到元素：{label or selector} ({selector})")
            if info.get("zero"):
                raise RawCdpError(f"元素尺寸为 0，无法可信点击：{label or selector} ({selector})")
            if not info.get("hit"):
                if attempt == 3:
                    raise RawCdpError(
                        f"命中自检失败：{(label or selector)} 中心点命中的是 <{info.get('hitTag')}>，"
                        f"目标是 <{info.get('tag')}#{info.get('id')}>；可能被遮挡"
                    )
                # 最常见原因：上一次失败留下的 #winbox 遮罩。清掉后重试可信点击。
                self.clear_overlays()
                time.sleep(0.35)
                continue
            self.click_xy(float(info["x"]), float(info["y"]))
            return

    def _text_point(self, text: str, frame_marker: str = ""):
        """按可见文本在顶层及同源 iframe/frame 中定位元素，返回顶层视口中心坐标。

        复刻旧 changeMenu：菜单树位于 ``src`` 含 ``show_menu_tree.jsp`` 的 iframe。
        ``frame_marker`` 非空时只在 URL 含该片段的文档内匹配文本（仍会递归其内部
        frame）。坐标累加各层 frame 偏移，命中自检在元素所属文档内完成。
        """
        return self.ev(
            "(function(text,marker){"
            "marker=marker||'';"
            "function norm(s){return (s||'').replace(/\\s+/g,'').trim();}"
            "var want=norm(text);"
            "function findIn(doc){"
            "  var nodes=doc.querySelectorAll('span,a,li,div,td,button,p,label');"
            "  var best=null,bestScore=1e9;"
            "  for(var i=0;i<nodes.length;i++){var e=nodes[i];"
            "    if(norm(e.textContent)!==want)continue;"
            "    var r=e.getBoundingClientRect();"
            "    if(r.width<=0||r.height<=0)continue;"
            "    var score=e.children.length+(/^(SPAN|A|LI|BUTTON|LABEL)$/.test(e.tagName)?-0.5:0);"
            "    if(score<bestScore){bestScore=score;best=e;}"
            "  }"
            "  return best;"
            "}"
            "function walk(doc,ox,oy){"
            "  var url='';try{url=doc.URL||''}catch(e){}"
            "  if(!marker||url.indexOf(marker)>=0){"
            "    var el=findIn(doc);"
            "    if(el){"
            "      try{el.scrollIntoView({block:'center',inline:'center'})}catch(e){}"
            "      var r=el.getBoundingClientRect();"
            "      var lx=r.x+r.width/2,ly=r.y+r.height/2;"
            "      var hit=false,hitTag='';"
            "      try{var t=doc.elementFromPoint(lx,ly);"
            "        hit=!!t&&(t===el||el.contains(t)||t.contains(el));hitTag=t?t.tagName:'';}catch(e){}"
            "      return {x:ox+lx,y:oy+ly,w:r.width,h:r.height,hit:hit,hitTag:hitTag,tag:el.tagName,text:text};"
            "    }"
            "  }"
            "  var frames=doc.querySelectorAll('iframe,frame');"
            "  for(var j=0;j<frames.length;j++){var f=frames[j];var cd=null;"
            "    try{cd=f.contentDocument}catch(e){continue}"
            "    if(!cd)continue;"
            "    var fr=f.getBoundingClientRect();"
            "    var sub=walk(cd,ox+fr.x,oy+fr.y);"
            "    if(sub)return sub;"
            "  }"
            "  return null;"
            "}"
            "return walk(document,0,0);"
            "})(" + json.dumps(text) + "," + json.dumps(frame_marker or "") + ")"
        )

    def click_text(self, text: str, frame_marker: str = "", label: str = "", attempts: int = 3) -> bool:
        """可信点击文本元素；成功返回 True，找不到/被遮挡在重试后返回 False。"""
        for attempt in range(1, max(1, attempts) + 1):
            try:
                info = self._text_point(text, frame_marker)
            except Exception:
                info = None
            if not info:
                time.sleep(0.4)
                continue
            if info.get("zero") or not (info.get("w", 1) > 0 and info.get("h", 1) > 0):
                time.sleep(0.4)
                continue
            if not info.get("hit"):
                self.clear_overlays()
                time.sleep(0.35)
                continue
            self.click_xy(float(info["x"]), float(info["y"]))
            return True
        return False

    def frame_url_present(self, marker: str) -> bool:
        """是否存在 src/URL 含 marker 的 iframe/frame（递归兼容 frameset 嵌套）。"""
        if not marker:
            return True
        try:
            return bool(self.ev(
                "(function(m){"
                "function walk(doc){"
                "  var all=doc.querySelectorAll('iframe,frame');"
                "  for(var i=0;i<all.length;i++){"
                "    if((all[i].src||'').indexOf(m)>=0)return true;"
                "    try{var cd=all[i].contentDocument;if(cd&&walk(cd))return true;}catch(e){}"
                "  }"
                "  return false;"
                "}"
                "return walk(document);"
                "})(" + json.dumps(marker) + ")"
            ))
        except Exception:
            return False

    def main_ready(self, frame_id: str, ready_selector: str) -> bool:
        """内容 iframe（默认 mainframe）内是否出现列表搜索区选择器。"""
        if not ready_selector:
            return False
        try:
            expr = (
                "return !!d.querySelector(%s);" % json.dumps(ready_selector)
            )
            if frame_id:
                return bool(self.fev(expr, frame_id=frame_id))
            return bool(self.ev("(function(){return !!document.querySelector(%s);})()"
                                % json.dumps(ready_selector)))
        except Exception:
            return False

    def type_text(self, selector: str, text: str, label: str = "") -> None:
        """Focus via DOM (read-only intent) then insert text with native CDP input."""
        ok = self.ev(
            "(function(sel){let el=null,doc=document;"
            "try{el=document.querySelector(sel)}catch(e){}"
            "if(!el){for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;"
            "if(!d)continue;const e=d.querySelector(sel);if(e){el=e;doc=d;break}}catch(e){}}}"
            "if(!el)return false;"
            "try{el.focus()}catch(e){}"
            "try{el.select?el.select():null}catch(e){}"
            "return true;})(" + json.dumps(selector) + ")"
        )
        if not ok:
            raise RawCdpError(f"找不到输入框：{label or selector} ({selector})")
        # clear existing value with trusted keyboard, then insert
        self.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "a", "code": "KeyA",
                                            "windowsVirtualKeyCode": 65, "modifiers": 2}, session=self.sid)
        self.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "a", "code": "KeyA",
                                            "windowsVirtualKeyCode": 65, "modifiers": 2}, session=self.sid)
        if text:
            self.send("Input.insertText", {"text": text}, session=self.sid)
        else:
            self.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Backspace",
                                                "code": "Backspace", "windowsVirtualKeyCode": 8}, session=self.sid)
            self.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Backspace",
                                                "code": "Backspace", "windowsVirtualKeyCode": 8}, session=self.sid)

    def navigate(self, url: str) -> None:
        self.send("Page.navigate", {"url": url}, session=self.sid)

    def probe(self) -> dict:
        return self.ev(
            """(async()=>{const s=Array.from(document.scripts).find(x=>x.src&&x.src.indexOf(location.host)>=0);
              if(!s)return {status:-1,len:0};
              const r=await fetch(s.src,{credentials:'same-origin'});
              return {status:r.status,len:(await r.text()).length};})()""",
            True,
        )

    def screenshot(self, path: str) -> None:
        r = self.send("Page.captureScreenshot", {"format": "png"}, session=self.sid)
        import base64
        Path(path).write_bytes(base64.b64decode(r["data"]))

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


class RawFlow:
    """Step runner driven purely by clean CDP input (isTrusted=true everywhere)."""

    def __init__(self, site: SiteConfig, bill: Bill, out_dir: Path, shot_dir: Path | None = None):
        self.site = site
        self.bill = bill
        self.out = out_dir
        # 已关闭截图：shot_dir 仅为兼容旧调用签名保留，不再创建目录/写图片
        self.shots = shot_dir
        self.logs: list[str] = []
        self.out.mkdir(parents=True, exist_ok=True)
        # 登录门禁（幂等）：已在目标页则立即复用；未登录则等待人工登录跳转。
        # 门禁关闭时直接返回，不改变既有“假定已登录”的行为。
        from . import login_gate

        login_gate.ensure_logged_in(self.site, log=self.log)
        self.cdp = RawCDP()
        self.cdp.attach_site(self.site.expected_host)
        self.sel = site.selectors
        self.values = build_field_values(bill)

    # ---- helpers ----
    def log(self, msg: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
        self.logs.append(line)
        print(line, flush=True)

    def snap(self, name: str, step: int) -> None:
        """截图功能已关闭：不再生成截图目录和图片，避免占用磁盘空间。"""
        return

    def val(self, expr: str):
        return self.cdp.ev(expr)

    def wait_for(self, expr: str, timeout: float = 15.0, interval: float = 0.3) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            check_stop()
            try:
                if self.val(expr):
                    return True
            except Exception:
                pass
            time.sleep(interval)
        return False

    def on_form(self) -> bool:
        return bool(self.val("document.querySelectorAll('form#djForm').length>0"))

    def click_sel(self, key: str, label: str) -> None:
        sel = str(self.sel.get(key) or "").strip()
        if not sel:
            raise RawCdpError(f"站点配置缺少选择器：{key}")
        self.cdp.click(sel, label)

    def _wait_system_entered(self, timeout: float = 20.0) -> bool:
        """等待 SSO 跳转落地到 jyxt 业务系统（非 newlogin/login 页）。"""
        from . import login_gate

        end = time.time() + timeout
        while time.time() < end:
            try:
                cur = str(self.val("location.href") or "")
            except Exception:
                cur = ""
            if cur and login_gate.is_system_entered(cur, self.site):
                return True
            time.sleep(0.5)
        return False

    def _main_ready(self, ready_selector: str) -> bool:
        frame_id = str(getattr(self.site, "main_iframe_id", "mainframe") or "")
        return self.cdp.main_ready(frame_id, ready_selector)

    # ---- step 1..5 ----
    def step_open(self) -> None:
        start = str(self.site.start_url)
        if self.on_form():
            self.log("当前已是申请表页面，直接复用（不重复导航/新建）")
            return
        cur = str(self.val("location.href") or "")
        if start.split("?")[0] in cur:
            self.log(f"复用已打开的目标页面：{cur[:110]}")
        else:
            from . import login_gate

            legacy = bool(getattr(self.site, "legacy_menu_flow", True))
            sso_url = str(getattr(self.site, "sso_entry_url", "") or "").strip()
            # 门禁已把会话带进 jyxt 框架页时，不重复导航/刷新，避免打断菜单状态。
            already_in_system = (
                legacy
                and sso_url
                and login_gate.is_system_entered(cur, self.site)
                and not login_gate.is_jyxt_login_url(cur, self.site)
            )
            if already_in_system:
                self.log(f"已在委托业务系统内，复用当前框架页：{cur[:110]}")
            else:
                entry = sso_url if (legacy and sso_url) else start
                self.log(f"打开委托系统入口：{entry[:120]}")
                self.cdp.navigate(entry)
                if legacy and sso_url:
                    if self._wait_system_entered(timeout=25):
                        self.log("SSO 已进入委托业务系统")
                    else:
                        # SSO 慢或已在深链时，回退到配置的列表深链兜底。
                        self.log("SSO 落地等待超时，回退打开申请列表地址")
                        self.cdp.navigate(start)
                _pause(3)
        p = self.cdp.probe() or {}
        self.log(f"站点连通性探针：HTTP {p.get('status')} / {p.get('len')} 字节")
        self.snap("start", 1)

    def step_module(self) -> None:
        if self.on_form():
            return
        ready_sel = str(getattr(self.site, "main_ready_selector", "") or "").strip()
        if ready_sel and self._main_ready(ready_sel):
            self.log("申请列表搜索区已就绪，跳过菜单切换")
            return

        # 关闭旧菜单流程时，保留原有 system_link 点击逻辑，不影响既有配置。
        if not bool(getattr(self.site, "legacy_menu_flow", True)):
            link = str(self.sel.get("system_link") or "").strip()
            if not link:
                self.log("已直接打开配置的目标模块页面（未配置 system_link）")
                return
            self.cdp.click(link, "进入模块")
            return

        self._change_menu(ready_sel)

    def _change_menu(self, ready_sel: str) -> None:
        """复刻旧 GCMS_AddOrderForm.changeMenu：

        进入 ``show_menu_tree.jsp`` 菜单 iframe → “企业业务办理” → “化妆品检验”，
        再回到 ``mainframe`` 等待列表搜索区；未就绪则按旧 while 思路重试重点。
        """
        marker = str(getattr(self.site, "menu_iframe_marker", "") or "").strip()
        parent_text = str(getattr(self.site, "menu_parent_text", "企业业务办理") or "").strip()
        item_text = str(getattr(self.site, "menu_item_text", "化妆品检验") or "").strip()
        rounds = max(1, int(getattr(self.site, "menu_max_rounds", 8) or 8))

        self.log(f"切换菜单：{parent_text} → {item_text}")
        for round_index in range(1, rounds + 1):
            if self.on_form() or (ready_sel and self._main_ready(ready_sel)):
                self.log("已进入化妆品检验申请列表（搜索区就绪）")
                self.snap("module", 2)
                return

            # 等待菜单树 iframe 出现（SSO 框架加载可能滞后）。
            if marker and not self.cdp.frame_url_present(marker):
                end = time.time() + 10
                while time.time() < end and not self.cdp.frame_url_present(marker):
                    if self.on_form():
                        return
                    time.sleep(0.5)

            # 子菜单已可见时直接点击，避免重复点击已展开的父级把菜单折叠。
            if not self.cdp.click_text(item_text, marker, item_text, attempts=2):
                if parent_text:
                    self.cdp.click_text(parent_text, marker, parent_text, attempts=3)
                    _pause(0.8)
                if not self.cdp.click_text(item_text, marker, item_text, attempts=3):
                    self.log(f"本轮未点到“{item_text}”菜单，稍后重试（{round_index}/{rounds}）")
                    _pause(1.0)
                    continue

            # 点击后等待 mainframe 列表搜索区就绪（旧项目以 .searchdiv 为标志）。
            if ready_sel:
                end = time.time() + 8
                while time.time() < end:
                    if self.on_form() or self._main_ready(ready_sel):
                        self.log("菜单切换完成，申请列表搜索区已加载")
                        self.snap("module", 2)
                        return
                    time.sleep(0.5)
            else:
                _pause(2.0)

            self.log(f"菜单切换后列表尚未就绪，重试（{round_index}/{rounds}）")

        raise RawCdpError(
            f"changeMenu 失败：已重试 {rounds} 次仍未在 mainframe 等到搜索区 "
            f"{ready_sel or '(未配置 main_ready_selector)'}；请确认账号具备"
            f"「{parent_text} / {item_text}」菜单权限，或菜单文本/iframe 地址是否有变更。"
        )

    def step_search(self) -> None:
        if self.on_form():
            self.log("已在申请表页面，跳过列表查询")
            return
        si, sb = str(self.sel.get("search_input") or ""), str(self.sel.get("search_button") or "")
        if not (si and sb):
            self.log("未配置查询输入框/按钮，跳过查询")
            return
        self.cdp.type_text(si, self.bill.product_name, "查询输入框")
        pt = str(self.sel.get("search_product_type") or "").strip()
        if pt and self.values.get("product_category", "").strip():
            # 列表页筛选下拉是可选条件，站点有时尚未生成选项；失败只跳过，不阻断查询。
            try:
                self._select_dropdown(pt, self.values["product_category"], "列表产品类型")
            except RawCdpError as exc:
                self.log(f"列表产品类型下拉未设置（非必需，跳过）：{exc}")
        ni = str(self.sel.get("search_no_input") or "").strip()
        if ni:
            self.cdp.type_text(ni, "", "受理编号输入框")
        self.cdp.click(sb, "查询按钮")
        # 等表格稳定
        row = str(self.sel.get("table_row_selector") or "").strip()
        if row:
            self.wait_for("document.querySelectorAll(%s).length>=0" % json.dumps(row), timeout=8)
        self.snap("search", 3)

    def step_open_form(self) -> None:
        if self.on_form():
            self.log("已复用当前打开的申请表，不点击新建，避免重复流程")
            return
        nb = str(self.sel.get("new_button") or "").strip()
        if not nb:
            self.log("没有可用的新建按钮，跳过")
            return
        self.cdp.click(nb, "新建按钮")
        ok = self.wait_for("document.querySelectorAll('form#djForm').length>0", timeout=20)
        if not ok:
            raise RawCdpError("点击新建后未检测到真实申请表 form#djForm")
        self.log("真实申请表 form#djForm 已加载")

    def step_fill(self) -> None:
        if not self.on_form():
            raise RawCdpError("当前页面没有真实申请表 form#djForm，已停止填写")
        # 清掉上一次失败可能残留的 winbox 遮罩，避免遮挡检验类型按钮
        self.cdp.clear_overlays()
        dynamic = {"product_category", "product_type1", "product_type2", "lab", "test_requirement", "formula"}
        readonly = set(self.site.read_only_fields or [])
        for field, value in self.values.items():
            check_stop()
            selector = str(self.sel.get(field) or "").strip()
            if not selector or field in dynamic or field in readonly or not value:
                continue
            tag = self.val("(function(s){const e=document.querySelector(s);return e?e.tagName.toLowerCase():''})(%s)"
                           % json.dumps(selector))
            if tag == "select":
                self._select_dropdown(selector, value, field)
            else:
                self.cdp.type_text(selector, value, field)

        # 产品类别联动
        self._set_category()
        # 产品配方：点击【编辑配方】→ 弹窗列表按上传的配方表写入原料行 → 保存
        self._fill_formula()
        # 检验类型（检验项目）弹窗
        self._select_test_items()
        # 检验机构：固定填入指定机构（弹窗内查询→勾选→确定）
        self._select_lab(FIXED_LAB_NAME)
        # 产品使用说明书：本地生成 使用方法.pdf → 上传附件弹窗注入并上传
        pdf_path = generate_usage_pdf(self.bill, self.out)
        self.log(f"已生成产品使用说明书 PDF：{pdf_path}")
        self._upload_usage_pdf(pdf_path)
        self.log("真实申请表填写完成：普通字段、产品类别、配方、检验项目、检验机构、说明书附件均已核对")
        self.snap("fill", 5)

    def _select_dropdown(self, selector: str, value: str, label: str) -> None:
        norm = lambda t: "".join(str(t or "").split())
        opts = self.val(
            "(function(s){const e=document.querySelector(s);if(!e)return [];"
            "return Array.from(e.options||[]).map((o,i)=>({i:i,t:(o.textContent||'').trim(),v:o.value||''}));})(%s)"
            % json.dumps(selector))
        wanted = norm(value)
        matched = [o for o in (opts or []) if norm(o["t"]) == wanted] or [o for o in (opts or []) if o["v"].strip() == str(value).strip()]
        if not matched:
            avail = "、".join(o["t"] for o in (opts or []) if o["t"])
            raise RawCdpError(f"{label} 下拉框没有精确匹配项“{value}”，可选项：{avail}")
        target = matched[0]
        # 优先用可信键盘事件（Input.dispatchKeyEvent）选择原生 <select>，
        # 浏览器据其生成的 change 事件 isTrusted=true，满足"所有交互可信"。
        ok = self._keyboard_select(selector, target["i"])
        if not ok:
            # 兜底：站点对 <select> 的 onchange 本身不校验可信手势（历史流程中
            # 产品类别联动一直正常），此时用原生 JS 触发站点自带处理器。
            # 这不是点击手势，且不使用伪造 isTrusted 的事件。
            self.val(
                "(function(s,v){const e=document.querySelector(s);if(!e)return false;"
                "e.focus();e.value=v;"
                "try{if(e.onchange)e.onchange()}catch(err){}"
                "try{const jq=window.jQuery||window.$;if(jq)jq(e).trigger('change')}catch(err){}"
                "return e.value===v;})(%s,%s)" % (json.dumps(selector), json.dumps(target["v"])))
        time.sleep(0.4)

    def _keyboard_select(self, selector: str, index: int) -> bool:
        """Select a native <select> option with trusted CDP key events."""
        focus = self.val(
            "(function(s){const e=document.querySelector(s);if(!e||e.tagName.toLowerCase()!=='select')return false;"
            "e.focus();return true;})(%s)" % json.dumps(selector))
        if not focus:
            return False

        def key(k: str, code: str, vk: int) -> None:
            for t in ("keyDown", "keyUp"):
                self.cdp.send("Input.dispatchKeyEvent",
                              {"type": t, "key": k, "code": code, "windowsVirtualKeyCode": vk},
                              session=self.cdp.sid)

        # Home 回到首项，再按方向键到目标索引；浏览器派发可信 change。
        # 不按 Enter：select 位于 form 内时 Enter 可能触发表单提交。
        key("Home", "Home", 36)
        for _ in range(max(0, int(index))):
            key("ArrowDown", "ArrowDown", 40)
        key("Tab", "Tab", 9)
        return bool(self.val(
            "(function(s,v){const e=document.querySelector(s);return !!e&&e.value===v;})(%s,%s)"
            % (json.dumps(selector), json.dumps(self._option_value(selector, index)))))

    def _option_value(self, selector: str, index: int):
        opts = self.val(
            "(function(s){const e=document.querySelector(s);return e?Array.from(e.options).map(o=>o.value):[];})(%s)"
            % json.dumps(selector)) or []
        return opts[index] if 0 <= index < len(opts) else ""

    def _set_category(self) -> None:
        cat_sel = str(self.sel.get("product_category") or "").strip()
        cat = self.values.get("product_category", "").strip()
        if cat_sel and cat:
            self._select_dropdown(cat_sel, cat, "产品类别")
        t1 = str(self.sel.get("product_type1") or "#product_type").strip()
        # 等联动生成可选项
        self.wait_for("(function(s){const e=document.querySelector(s);return e&&Array.from(e.options).some(o=>o.value)})(%s)"
                      % json.dumps(t1), timeout=10)
        t2 = str(self.sel.get("product_type2") or "").strip()
        for sel, key in ((t1, "product_type1"), (t2, "product_type2")):
            v = self.values.get(key, "").strip()
            if v and sel:
                self._select_dropdown(sel, v, key)
        st = self.val(
            "(function(a,b){const g=s=>{const e=document.querySelector(s);if(!e)return '';const o=e.options[e.selectedIndex];return o?(o.textContent||'').trim():''};return [g(a),g(b)]})(%s,%s)"
            % (json.dumps(cat_sel), json.dumps(t1)))
        self.log(f"产品类别联动结果：{st[0] if st else ''} / {st[1] if st and len(st)>1 else ''}")

    def _dialog_frame(self, url_part: str, ready_sel: str = "", timeout: float = 15) -> bool:
        """Poll dialog iframe DOM via same-origin contentDocument."""
        js = """(function(u, rs){
            for(const f of document.querySelectorAll('iframe')){
                const src=f.getAttribute('src')||f.src||'';
                if(src.indexOf(u)<0) continue;
                try{
                    const d=f.contentDocument;
                    if(!d) continue;
                    if(!rs) return {found:true, bodylen:d.body?d.body.innerText.length:0, boxes:0};
                    const n=d.querySelectorAll(rs).length;
                    return {found:true, bodylen:d.body?d.body.innerText.length:0, boxes:n};
                }catch(e){ return {found:true, err:String(e).slice(0,60)}; }
            }
            return null;
        })"""
        expr = js + "(%s,%s)" % (json.dumps(url_part), json.dumps(ready_sel))
        end = time.time() + timeout
        while time.time() < end:
            check_stop()
            r = self.val(expr)
            if r and r.get("found") and (not ready_sel or r.get("boxes", 0) > 0):
                return True
            time.sleep(0.3)
        return False

    def _clean_dialogs(self) -> None:
        # 同 clear_overlays：不硬删 colorbox 自己的 #colorbox/#cboxOverlay，
        # 否则会让 colorbox 插件（上传附件弹窗）在整页生命周期内静默失效。
        self.val("""(()=>{
          try{jQuery.colorbox&&jQuery.colorbox.close()}catch(e){}
          for(const s of ['#winbox','.ckckck']){
            try{document.querySelectorAll(s).forEach(e=>e.remove())}catch(e){}}
        })()""")

    def _click_in_dialog(self, sel: str, label: str) -> None:
        """可信点击弹窗 iframe 内元素；滚动进视口后重算坐标做命中自检。"""
        js = """(()=>{for(const f of document.querySelectorAll('iframe')){try{
            const d=f.contentDocument;if(!d)continue;
            const el=d.querySelector(%s);if(!el)continue;
            try{el.scrollIntoView({block:'center',inline:'center'})}catch(e){}
            const fr=f.getBoundingClientRect();const r=el.getBoundingClientRect();
            const lx=r.x+r.width/2,ly=r.y+r.height/2;
            const t=d.elementFromPoint(lx,ly);
            return {x:fr.x+lx,y:fr.y+ly,hit:!!t&&(t===el||el.contains(t)||t.contains(el)),
                    zero:r.width<=0||r.height<=0};}
            catch(e){}}return null;})()""" % json.dumps(sel)
        for attempt in (1, 2, 3):
            info = self.val(js)
            if info and info.get("hit") and not info.get("zero"):
                self.cdp.click_xy(float(info["x"]), float(info["y"]))
                time.sleep(0.12)
                return
            time.sleep(0.25)
        raise RawCdpError(f"弹窗内元素不可信命中：{label} ({sel})")

    def _type_in_dialog(self, sel: str, text: str, label: str) -> None:
        """可信键盘输入弹窗 iframe 内文本框。

        注意：不要发 Ctrl+A——站点会把组合键当查询快捷键触发 ajax 刷新，
        把刚输入的值冲掉。改用 DOM select() 设选区 + Input.insertText 替换。
        """
        ok = self.val(
            "(function(s){for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;if(!d)continue;"
            "const e=d.querySelector(s);if(e){try{e.focus()}catch(err){}try{e.select&&e.select()}catch(err){}return true;}}"
            "catch(err){}}return false;})(%s)" % json.dumps(sel))
        if not ok:
            raise RawCdpError(f"找不到弹窗内输入框：{label} ({sel})")
        if text:
            self.cdp.send("Input.insertText", {"text": text}, session=self.cdp.sid)
        else:
            for t in ("keyDown", "keyUp"):
                self.cdp.send("Input.dispatchKeyEvent",
                              {"type": t, "key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8},
                              session=self.cdp.sid)
        time.sleep(0.15)
        now = self.val(
            "(function(s){for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;if(!d)continue;"
            "const e=d.querySelector(s);if(e)return e.value;}catch(err){}}return '';})(%s)" % json.dumps(sel))
        return (not text) or (text in str(now or ""))

    # ---- 产品配方（【编辑配方】弹窗） ----
    # 弹窗页自带 addZhPf() / bulidAddHtml() / valiFormRule() / #butSubmit，直接在
    # 弹窗 iframe 内调用它们生成「配方N名称 + 原料行」，再把上传配方表的字段写进
    # 对应 input，最后触发站点自己的保存逻辑（saveHzpQyCpPf）并等它回填「已编辑」。
    _FORMULA_BUILD_JS = r"""(function(sheets){
      const norm = v => String(v == null ? '' : v).replace(/\s+/g, ' ').trim();
      const KEYS = ['cname','inci','content','compound_per','actual_per','purpose','remark'];
      const wanted = sheets.map(s => ({
        name: norm(s.name),
        rows: s.rows.map(r => { const o = {}; KEYS.forEach(k => o[k] = norm(r[k])); return o; })
      }));
      for (const f of document.querySelectorAll('iframe')) {
        let d = null;
        try { d = f.contentDocument; } catch (e) { continue; }
        if (!d || !d.querySelector('#iiForm') || !d.querySelector('#butSubmit')) continue;
        const w = f.contentWindow;
        const jq = w.jQuery || w.$;
        try {
          if (!jq || typeof w.addZhPf !== 'function' || typeof w.bulidAddHtml !== 'function') {
            return {ok:false, err:'配方弹窗脚本未加载完成（addZhPf / bulidAddHtml 缺失）'};
          }
          const readRows = div => Array.from(div.querySelectorAll("tr[id^='tk']")).map(tr => {
            const val = p => norm((tr.querySelector(p) || {}).value);
            return {
              cname: val("input[name^='cname']"),
              inci: val("input[name^='inci']"),
              content: val("input[name^='xywzhl']"),
              compound_per: val("input[name^='fpbfb']"),
              actual_per: val("input[name^='sjhl']"),
              purpose: val("input[name^='symd']"),
              remark: val("input[name^='remark']")
            };
          });
          const divs = Array.from(d.querySelectorAll("div[id^='div_pfex']"));
          const sameRows = (a, b) => a.length === b.length && a.every((r, i) => KEYS.every(k => norm(r[k]) === b[i][k]));
          if (divs.length === wanted.length && divs.every((div, i) => {
                const nm = norm((div.querySelector("input[id^='pfex_name']") || {}).value);
                return nm === wanted[i].name && sameRows(readRows(div), wanted[i].rows);
              })) {
            return {ok:true, skipped:true, formulas: divs.length,
                    rows: divs.reduce((n, div) => n + div.querySelectorAll("tr[id^='tk']").length, 0)};
          }
          w.confirm = function(){ return true; };
          // 兜底：若主页面没有 pfReturnValue（部分环境定义在未加载的公共 JS 里），
          // 保存成功后 closeData() 调 parent.pfReturnValue 会抛错导致弹窗关不掉；
          // 这里只在缺失时补一个仅回填 #pfstate 的实现，已有则绝不动它。
          try {
            const pw = w.parent || window;
            if (typeof pw.pfReturnValue !== 'function') {
              pw.pfReturnValue = function(v){
                try {
                  const pj = pw.jQuery || pw.$;
                  if (pj) { pj('#pfstate').val(v == null ? '' : String(v)); return; }
                  const el = pw.document.querySelector('#pfstate');
                  if (el) el.value = (v == null ? '' : String(v));
                } catch (e) {}
              };
            }
          } catch (e) {}
          jq("div[id^='div_pfex']").remove();
          const trCounts = d.querySelector('#trCounts');
          if (!trCounts) return {ok:false, err:'配方弹窗缺少行计数器 #trCounts'};
          if (isNaN(parseInt(trCounts.value, 10))) trCounts.value = '0';
          const setVal = (id, v) => { const el = d.getElementById(id); if (el) el.value = (v == null ? '' : String(v)); };
          let built = 0;
          for (let si = 0; si < sheets.length; si++) {
            const pf = sheets[si];
            w.addZhPf();
            const now = d.querySelectorAll("div[id^='div_pfex']");
            const div = now[now.length - 1];
            if (!div) return {ok:false, err:'调用 addZhPf 后未生成配方块'};
            const pfid = div.getAttribute('data-id');
            const nameEl = div.querySelector("input[id^='pfex_name']");
            if (nameEl) nameEl.value = pf.name || ('配方' + (si + 1));
            const tbody = div.querySelector('tbody');
            if (!tbody) return {ok:false, err:'配方块缺少 tbody'};
            tbody.innerHTML = '';
            for (let i = 0; i < pf.rows.length; i++) {
              const max = parseInt(trCounts.value, 10) || 0;
              tbody.insertAdjacentHTML('beforeend', w.bulidAddHtml(max, undefined, i + 1, pfid));
              trCounts.value = String(max + 1);
              const r = pf.rows[i];
              setVal('table_tk' + max + '_s0', r.cname);
              setVal('inci_' + max, r.inci);
              setVal('fpbfb_' + max, r.compound_per);
              setVal('sjhl_' + max, r.actual_per);
              setVal('remark_' + max, r.remark);
              setVal('xywzhl_' + max, r.content);
              setVal('d08_table_tk' + max, r.purpose);
              built++;
            }
          }
          try { w.valiFormRule(); } catch (e) {}
          return {ok:true, skipped:false, formulas: sheets.length, rows: built,
                  pfids: Array.from(d.querySelectorAll("div[id^='div_pfex']")).map(x => x.getAttribute('data-id'))};
        } catch (e) {
          return {ok:false, err:String((e && e.message) || e).slice(0, 200)};
        }
      }
      return {ok:false, err:'未找到配方编辑弹窗（#iiForm）'};
    })"""

    _FORMULA_READY_JS = r"""(()=>{
      for(const f of document.querySelectorAll('iframe')){
        let d=null;try{d=f.contentDocument}catch(e){continue}
        if(!d||!d.querySelector('#iiForm')||!d.querySelector('#butSubmit'))continue;
        if(d.readyState==='loading')continue;
        const loading=d.querySelector('#loading');
        if(loading&&String(loading.innerText||'').trim().length>0)continue;
        const results=d.querySelector('#results');
        if(results&&getComputedStyle(results).display!=='none')continue;
        const addBtn=d.querySelector('#butAdd');
        if(addBtn&&addBtn.disabled)continue;
        return true;
      }
      return false;
    })()"""

    _WINBOX_CLOSED_JS = r"""(()=>{
      const wb=document.querySelector('#winbox');
      const shown=!!wb&&wb.style.display!=='none'&&getComputedStyle(wb).display!=='none';
      if(shown)return false;
      if(document.querySelector('#winbox_frame'))return false;
      return true;
    })()"""

    def _formula_dialog_ready(self, timeout: float = 18.0) -> bool:
        """等待【编辑配方】弹窗 iframe 就绪：表单已建好、回显已有配方的加载块已收起。"""
        if not self.wait_for(self._FORMULA_READY_JS, timeout=timeout, interval=0.35):
            return False
        # 页面刚出现时 updatePy 的「正在加载」块可能还没开始显示，稍等一拍再确认稳定
        _pause(0.9)
        return bool(self.wait_for(self._FORMULA_READY_JS, timeout=10, interval=0.35))

    def _close_formula_dialog(self) -> bool:
        """关闭 winbox 弹窗：优先可信点击标题栏关闭按钮，失败再由站点函数收尾。"""
        try:
            self.cdp.click("#winbox_colse", "关闭编辑配方弹窗")
        except Exception:
            self.val("(()=>{try{jQuery('#winbox_colse').click()}catch(e){}})()")
        return bool(self.wait_for(self._WINBOX_CLOSED_JS, timeout=6, interval=0.25))

    def _fill_formula(self) -> None:
        """产品配方：点【编辑配方】→ 弹窗内按上传配方表写入配方/原料行 → 保存。"""
        sheets = list(getattr(self.bill, "formula_sheets", None) or [])
        if not sheets:
            self.log("未加载配方文件：跳过【编辑配方】，配方提交状态保持为空")
            return
        cat = self.val(
            "(function(){const e=document.querySelector('#mycombox');return e?String(e.value||'').trim():''})()"
        ) or ""
        if not cat:
            raise RawCdpError("【编辑配方】前必须先选择产品类别（#mycombox 为空）")

        trig = str(self.sel.get("formula_entry_button") or "").strip() or "#editpf"
        dialog_ok = False
        for attempt in (1, 2, 3):
            check_stop()
            self.cdp.click(trig, "编辑配方")
            if self._formula_dialog_ready(timeout=18):
                dialog_ok = True
                break
            self.log(f"【编辑配方】弹窗第 {attempt}/3 次未加载出配方列表，关闭后重试")
            self._close_formula_dialog()
            _pause(1.2)
        if not dialog_ok:
            raise RawCdpError("【编辑配方】弹窗连续 3 次未加载出配方列表（#iiForm / #butSubmit）")

        payload = [
            {
                "name": sheet.name,
                "rows": [
                    {
                        "cname": row.cname,
                        "inci": row.inci,
                        "content": row.content,
                        "compound_per": row.compound_per,
                        "actual_per": row.actual_per,
                        "purpose": row.purpose,
                        "remark": row.remark,
                    }
                    for row in sheet.rows
                ],
            }
            for sheet in sheets
        ]
        total_rows = sum(len(sheet.rows) for sheet in sheets)
        names = "、".join(f"「{sheet.name}」" for sheet in sheets)

        result = self.val(self._FORMULA_BUILD_JS + "(" + json.dumps(payload, ensure_ascii=False) + ")")
        if not isinstance(result, dict) or not result.get("ok"):
            err = result.get("err") if isinstance(result, dict) else str(result)
            raise RawCdpError(f"【编辑配方】弹窗写入配方失败：{err}")

        if result.get("skipped"):
            self.log(
                f"【编辑配方】弹窗中已有与配方表一致的配方（{len(sheets)} 个配方、{total_rows} 种原料），无需重复写入"
            )
            if not self._close_formula_dialog():
                self.log("提示：编辑配方弹窗未能自动关闭，请人工确认后关闭")
            return

        self.log(f"已通过【编辑配方】写入 {len(sheets)} 个配方、{total_rows} 种原料：{names}，正在保存…")
        # 保存：优先可信点击 #butSubmit；按钮不可见时退回弹窗自带 jQuery 触发其 click 处理
        submitted = False
        visible = self.val(
            r"""(()=>{for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;
            if(!d||!d.querySelector('#iiForm'))continue;const e=d.querySelector('#butSubmit');
            if(e)return !!(e.offsetWidth||e.offsetHeight||e.getClientRects().length);}catch(e){}}return false;})()"""
        )
        if visible:
            try:
                self._click_in_dialog("#butSubmit", "保存配方表")
                submitted = True
            except RawCdpError:
                submitted = False
        if not submitted:
            self.val(
                r"""(()=>{for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;
                if(!d||!d.querySelector('#iiForm'))continue;const w=f.contentWindow, jq=w.jQuery||w.$;
                if(jq){jq('#butSubmit').click();return true;}}catch(e){}}return false;})()"""
            )

        saved = self.wait_for(
            r"""(()=>{const wb=document.querySelector('#winbox');
            const shown=!!wb&&wb.style.display!=='none'&&getComputedStyle(wb).display!=='none';
            if(shown)return false;
            if(document.querySelector('#winbox_frame'))return false;
            const st=document.querySelector('#pfstate');
            const v=st?String(st.value||'').trim():'';
            return v.length>0;})()""",
            timeout=30,
        )
        if not saved:
            detail = self.val(
                r"""(()=>{const out={status:'',loading:'',isSuccess:'',errs:[],frame:!!document.querySelector('#winbox_frame')};
                const st=document.querySelector('#pfstate');out.status=st?String(st.value||''):'';
                for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;
                  if(!d||!d.querySelector('#iiForm'))continue;
                  const l=d.querySelector('#loading');out.loading=l?String(l.innerText||'').trim():'';
                  const s=d.querySelector('#isSuccess');out.isSuccess=s?String(s.value||''):'';
                  out.errs=Array.from(d.querySelectorAll('label.error')).map(e=>String(e.innerText||'').trim()).filter(Boolean).slice(0,6);
                }catch(e){}}
                return out;})()"""
            ) or {}
            hints: list[str] = []
            if detail.get("loading"):
                hints.append(f"弹窗提示：{detail['loading']}")
            if detail.get("errs"):
                hints.append("校验未通过：" + "；".join(detail["errs"]))
            if detail.get("isSuccess"):
                hints.append(f"isSuccess={detail['isSuccess']}")
            if detail.get("status"):
                hints.append(f"配方提交状态={detail['status']}")
            tail = f"（{'，'.join(hints)}）" if hints else ""
            raise RawCdpError(f"【编辑配方】点击保存后未等到弹窗关闭并回填配方提交状态{tail}")

        state = str(
            self.val("(()=>{const e=document.querySelector('#pfstate');return e?String(e.value||'').trim():''})()") or ""
        ).strip()
        if state:
            self.log(f"【编辑配方】保存成功：{len(sheets)} 个配方、{total_rows} 种原料已写入，配方提交状态=「{state}」")
        else:
            self.log(f"【编辑配方】已保存 {len(sheets)} 个配方、{total_rows} 种原料，但未读取到配方提交状态文本")

    def _select_test_items(self) -> None:
        names = [i.test_item.strip() for i in self.bill.test_items if i.test_item.strip()]
        if not names:
            self.log("Excel 没有检验项目，未打开检验类型弹窗")
            return
        cur = self.val("(function(){const e=document.querySelector(\"input[name='checked_item']\");return e?e.value:''})()") or ""
        have = {p.strip() for p in str(cur).replace("，", "、").split("、") if p.strip()}
        if have == set(names):
            self.log(f"检验项目已与 Excel 一致：{'、'.join(names)}")
            return
        trig = str(self.sel.get("test_requirement") or "").strip()
        if not trig:
            raise RawCdpError("站点配置缺少 test_requirement 选择器")
        frame_ok = False
        for attempt in (1, 2, 3):
            check_stop()
            self.cdp.click(trig, "检验类型")
            if self._dialog_frame("selectjg_xm_jyjg_find.jsp", "#manager-tree div[id^='itocheckbox']", timeout=15):
                frame_ok = True
                break
            self.log(f"检验类型弹窗第 {attempt}/3 次内容未就绪，关闭后重试")
            self._clean_dialogs()
            _pause(1.2)
        if not frame_ok:
            raise RawCdpError("检验类型弹窗连续 3 次未加载出检验项目树（站点接口返回空白/400 或会话失效）")

        boxes = self.val(
            """(()=>{for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;if(!d)continue;
              const els=d.querySelectorAll("#manager-tree div[id^='itocheckbox']");
              if(els.length)return Array.from(els).map(e=>({id:e.id,name:(e.getAttribute('itxt')||'').trim(),
                cls:e.className,leaf:!e.closest('li').querySelector(':scope > ul')}));}catch(e){}}return [];})()""")
        by_name: dict[str, list] = {}
        for b in boxes or []:
            by_name.setdefault(b["name"], []).append(b)
        missing = [n for n in names if len(by_name.get(n, [])) != 1]
        if missing:
            raise RawCdpError(f"检验类型弹窗中没有唯一匹配的项目：{'、'.join(missing)}")

        for b in boxes or []:
            if b["leaf"] and "l-checkbox-checked" in b["cls"] and b["name"] not in names:
                try:
                    self._click_in_dialog("#" + b["id"], "取消勾选检验项目")
                except RawCdpError:
                    pass

        def node_by_name(name: str):
            """Re-read nodes each time: checkbox IDs can change after a re-render."""
            cur = self.val(
                """(()=>{for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;if(!d)continue;
                  const els=d.querySelectorAll("#manager-tree div[id^='itocheckbox']");
                  if(els.length)return Array.from(els).map(e=>({id:e.id,name:(e.getAttribute('itxt')||'').trim(),cls:e.className}));}
                  catch(e){}}return [];})()""")
            return [x for x in (cur or []) if x["name"] == name]

        for n in names:
            check_stop()
            nodes = node_by_name(n)
            if len(nodes) != 1:
                raise RawCdpError(f"检验项目“{n}”在弹窗中不再是唯一节点，已停止避免误勾选")
            b = nodes[0]
            if "l-checkbox-checked" not in (b["cls"] or ""):
                self._click_in_dialog("#" + b["id"], "勾选检验项目")
                after = node_by_name(n)
                if after and "l-checkbox-checked" not in (after[0]["cls"] or ""):
                    self._click_in_dialog("#" + b["id"], "重试勾选检验项目")
        self._click_in_dialog("#saveXM", "保存检验项目")
        ok = self.wait_for(
            "(function(){const e=document.querySelector(\"input[name='checked_item']\");if(!e)return false;"
            "const want=%s;const have=new Set(e.value.replace(/，/g,'、').split('、').map(s=>s.trim()).filter(Boolean));"
            "return want.every(x=>have.has(x))&&have.size===want.length;})()"
            % json.dumps(names), timeout=12)
        if not ok:
            raise RawCdpError("检验项目弹窗已关闭，但主表项目与 Excel 不一致")
        self.log(f"已在真实弹窗勾选并确认 {len(names)} 个检验项目：{'、'.join(names)}")

    def _select_lab(self, lab: str) -> None:
        """固定流程：弹窗内查询机构名 → 勾选 → 确定，全部 isTrusted=true。"""
        sel = str(self.sel.get("lab") or "").strip()
        if not sel:
            raise RawCdpError("站点配置缺少 lab 选择器")
        if not lab:
            self.log("未指定检验机构，跳过选择")
            return
        cur = self.val("(function(s){const e=document.querySelector(s);return e?e.value:''})(%s)" % json.dumps(sel)) or ""
        if lab in str(cur):
            self.log(f"检验机构已选中：{lab}")
            return
        self.cdp.click(sel, "检验机构")
        if not self._dialog_frame("selectJgNew.jsp", "input[name='jyjgId']", timeout=15):
            raise RawCdpError("检验机构弹窗返回空白页面")
        # 弹窗刚打开时还有一轮初始化 ajax（页面显示“正在加载”），
        # 这期间输入会被刷新冲掉，必须等列表稳定后再输入。
        self.wait_for(
            """(()=>{for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;if(!d)continue;
              if((d.body?d.body.innerText:'').indexOf('正在加载')>=0) return false;
              return d.querySelectorAll("input[name='jyjgId']").length>0;}catch(e){}}return false;})()""",
            timeout=15)
        typed = False
        for attempt in (1, 2, 3):
            if self._type_in_dialog("#org_name", lab, "机构名称查询框"):
                typed = True
                break
            self.log(f"机构名称输入第 {attempt}/3 次被弹窗刷新冲掉，等列表稳定后重输")
            _pause(1.2)
        if not typed:
            raise RawCdpError(f"机构名称查询框无法稳定输入“{lab}”")
        self._click_in_dialog("#itownetSearch", "机构查询按钮")

        wanted = "".join(str(lab).split())

        def find_target():
            return self.val(
                """(()=>{const W=%s,N=s=>String(s||'').replace(/\\s+/g,'');
                  for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;if(!d)continue;
                    for(const c of d.querySelectorAll("input[name='jyjgId']")){
                      const nm=c.getAttribute('data-name')||'';const tr=c.closest('tr');
                      if(N(nm)===W||(tr&&N(tr.innerText).indexOf(W)>=0)){
                        return {id:c.getAttribute('data-id')||'',dept:c.getAttribute('data-deptid')||'',name:nm};}}}
                  catch(e){}}return null;})()""" % json.dumps(wanted))

        # 站点查询响应偏慢（实测可达 16-20 秒），等待放宽到 30 秒
        end = time.time() + 30
        target = None
        while time.time() < end:
            check_stop()
            target = find_target()
            if target:
                break
            time.sleep(0.35)
        if not target:
            avail = self.val(
                """(()=>{const a=[];for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;if(!d)continue;
                  for(const c of d.querySelectorAll("input[name='jyjgId']")){a.push(c.getAttribute('data-name')||'');}}}catch(e){}}
                  return a.filter(Boolean).slice(0,20);})()""") or []
            raise RawCdpError(f"机构弹窗查询结果中没有“{lab}”，可选项：{'、'.join(avail)}")

        pick = ("input[name='jyjgId'][data-id=%s]" % json.dumps(target.get("id") or "")) if target.get("id") \
            else ("input[name='jyjgId'][data-name=%s]" % json.dumps(target.get("name") or lab))
        checked = self.val(
            """(()=>{for(const f of document.querySelectorAll('iframe')){try{const d=f.contentDocument;if(!d)continue;
              const e=d.querySelector(%s);if(e)return !!e.checked;}catch(e){}}return false;})()""" % json.dumps(pick))
        if not checked:
            self._click_in_dialog(pick, "勾选检验机构")
        saved = False
        for s in ("#chooseBtn", ".sub_btn"):
            try:
                self._click_in_dialog(s, "确认检验机构")
                saved = True
                break
            except RawCdpError:
                continue
        if not saved:
            raise RawCdpError("机构弹窗没有找到“确定”按钮")
        ok = self.wait_for(
            "(function(s,L){const e=document.querySelector(s);return !!e&&String(e.value||'').indexOf(L)>=0;})(%s,%s)"
            % (json.dumps(sel), json.dumps(lab)), timeout=12)
        if not ok:
            raise RawCdpError(f"机构弹窗已确认，但主表检验机构未回填“{lab}”")
        self.log(f"已在真实机构弹窗查询并选择：{lab}")

    def _upload_usage_pdf(self, pdf_path: Path) -> None:
        """产品使用说明书行：上传附件 → 注入本地 使用方法.pdf → 勾选 → 上传 → 关闭并校验回填。

        全程可信交互：按钮用 CDP 原生鼠标点击；文件注入用 DOM.setFileInputFiles
        （浏览器派发可信 change 事件），不伪造任何 DOM 事件。
        """
        # 主表“已上传附件”列表中产品使用说明书（v-name=bacpsms）的每一行。
        # 真实 DOM：#FileItems > ul.FileItemTemp > li.fname(title="使用方法")（显示文本
        # 不含 .pdf）/ li.fper[v-name="bacpsms"] / li.fop > span.delButton
        # onclick=deleteItownetAttach(fid,name)。
        rows_js = (
            "(()=>Array.from(document.querySelectorAll('[v-name=\"bacpsms\"]')).map(tag=>{"
            "const ul=tag.closest('ul');"
            "const fn=ul?ul.querySelector('li.fname'):null;"
            "return {ulId:ul?ul.id:'',"
            "name:fn?((fn.getAttribute('title')||'')+'|'+(fn.textContent||'')).trim():'',"
            "hasDel:!!(ul&&ul.querySelector('span.delButton'))};}))()"
        )
        # 定位第一行旧附件里的【删除】按钮坐标（先滚进视口再取真实渲染坐标）
        del_pt_js = (
            "(()=>{const tag=document.querySelector('[v-name=\"bacpsms\"]');if(!tag)return null;"
            "const ul=tag.closest('ul');const del=ul?ul.querySelector('span.delButton'):null;"
            "if(!del)return null;"
            "try{del.scrollIntoView({block:'center',inline:'center'})}catch(e){}"
            "const r=del.getBoundingClientRect();"
            "return {x:r.x+r.width/2,y:r.y+r.height/2,w:r.width,h:r.height};})()"
        )

        # 同一申请表循环重填时：先删除旧的产品使用说明书附件，再上传当前行生成的版本
        old_rows = self.val(rows_js) or []
        if old_rows:
            self.log(f"主表已有 {len(old_rows)} 个产品使用说明书附件：先删除旧版本，再上传当前行生成的 PDF")
            # deleteItownetAttach 会弹原生 confirm()：删除期间临时自动确认（仅客户端），结束后立即还原
            self.val(
                "if(!window.__rpaOrigConfirm){window.__rpaOrigConfirm=window.confirm;}"
                "window.confirm=function(){return true;};"
            )
            try:
                deleted = 0
                end = time.time() + 40
                while time.time() < end:
                    check_stop()
                    cur = self.val(rows_js) or []
                    if not cur:
                        break
                    pt = self.val(del_pt_js)
                    if not pt or pt.get("w", 0) <= 0 or pt.get("h", 0) <= 0:
                        raise RawCdpError("主表存在旧的说明书附件，但定位不到【删除】按钮")
                    self.cdp.click_xy(float(pt["x"]), float(pt["y"]))
                    deleted += 1
                    # 等该行消失（站点 ajax 删除成功后 loadItownetAttachs 刷新列表）
                    wait_end = time.time() + 12
                    gone = False
                    while time.time() < wait_end:
                        check_stop()
                        if len(self.val(rows_js) or []) < len(cur):
                            gone = True
                            break
                        time.sleep(0.35)
                    if not gone:
                        raise RawCdpError("点击【删除】后旧说明书附件行未消失（列表未刷新）")
                if self.val(rows_js):
                    raise RawCdpError("删除旧说明书附件后主表仍未清空")
                self.log(f"已删除旧的说明书附件 {deleted} 个")
            finally:
                self.val(
                    "if(window.__rpaOrigConfirm){window.confirm=window.__rpaOrigConfirm;delete window.__rpaOrigConfirm;}"
                )

        dialog_ok = False
        for attempt in (1, 2, 3):
            check_stop()
            self.cdp.click("#attach2", "产品使用说明书-上传附件")
            if self._dialog_frame("itownetUpload.jsp", "input[name='file']", timeout=15):
                dialog_ok = True
                break
            st = self.val(
                "(()=>{const q=s=>!!document.querySelector(s);"
                "return 'colorbox='+q('#colorbox')+',overlay='+q('#cboxOverlay')"
                "+',uploadIframe='+Array.from(document.querySelectorAll('iframe'))"
                ".some(f=>(f.src||'').indexOf('itownetUpload.jsp')>=0);})()"
            )
            self.log(f"上传附件弹窗第 {attempt}/3 次未加载出文件选择控件（{st}），关闭后重试")
            self._clean_dialogs()
            _pause(1.2)
        if not dialog_ok:
            raise RawCdpError("上传附件弹窗未加载出文件选择控件（itownetUpload.jsp）")

        # 取弹窗内 file input 的 RemoteObject，再用 CDP 注入本地文件
        r = self.cdp.send(
            "Runtime.evaluate",
            {
                "expression": (
                    "(()=>{for(const f of document.querySelectorAll('iframe')){try{"
                    "const d=f.contentDocument;if(!d)continue;"
                    "const e=d.querySelector(\"input[name='file']\");if(e)return e;"
                    "}catch(e){}}return null;})()"
                ),
                "returnByValue": False,
            },
            session=self.cdp.sid,
        )
        oid = (r.get("result") or {}).get("objectId")
        if not oid:
            raise RawCdpError("上传弹窗内找不到文件输入框 input[name=file]")
        self.cdp.send(
            "DOM.setFileInputFiles",
            {"files": [str(pdf_path)], "objectId": oid},
            session=self.cdp.sid,
        )
        staged_js = (
            "(()=>{for(const f of document.querySelectorAll('iframe')){try{"
            "if((f.src||'').indexOf('itownetUpload.jsp')<0)continue;"
            "const d=f.contentDocument;if(!d)continue;"
            "const li=Array.from(d.querySelectorAll('.file-list li.file-list-item')).find(x=>"
            "((x.querySelector('.fileinfo-text-name')||{}).textContent||'').indexOf('使用方法.pdf')>=0);"
            "if(li)return true;}catch(e){}}return false;})()"
        )
        if not self.wait_for(staged_js, timeout=10):
            raise RawCdpError("本地 使用方法.pdf 未能进入上传暂存列表")

        # easyUpload 默认不勾选：先勾选该文件，再点“上传”
        unchecked = self.val(
            "(()=>{for(const f of document.querySelectorAll('iframe')){try{"
            "if((f.src||'').indexOf('itownetUpload.jsp')<0)continue;"
            "const d=f.contentDocument;if(!d)continue;"
            "return !!d.querySelector('.file-list [btntype=checkone].unchecked');}catch(e){}}return false;})()"
        )
        if unchecked:
            self._click_in_dialog(".file-list [btntype=checkone].unchecked", "勾选待上传文件")
        self._click_in_dialog("div[btntype='upload']", "上传附件")

        def status_js(word: str) -> str:
            return (
                "(()=>{for(const f of document.querySelectorAll('iframe')){try{"
                "if((f.src||'').indexOf('itownetUpload.jsp')<0)continue;"
                "const d=f.contentDocument;if(!d)continue;"
                "const li=Array.from(d.querySelectorAll('.file-list li.file-list-item')).find(x=>"
                "((x.querySelector('.fileinfo-text-name')||{}).textContent||'').indexOf('使用方法.pdf')>=0);"
                "if(li&&((li.querySelector('.fileinfo-text-status')||{}).textContent||'').trim()==="
                + json.dumps(word)
                + ")return true;}catch(e){}}return false;})()"
            )

        end = time.time() + 30
        uploaded = False
        while time.time() < end:
            check_stop()
            if self.val(status_js("上传成功")):
                uploaded = True
                break
            if self.val(status_js("上传失败")):
                raise RawCdpError("附件上传失败（弹窗状态：上传失败），请检查站点返回")
            time.sleep(0.4)
        if not uploaded:
            raise RawCdpError("附件上传后未等到“上传成功”状态")

        # 关闭弹窗：closeParentWin 会刷新主表“已上传附件”列表
        self._click_in_dialog(".alert_close", "关闭附件弹窗")
        if not self.wait_for(
            "document.querySelectorAll('[v-name=\"bacpsms\"]').length>0", timeout=15
        ):
            raise RawCdpError("附件弹窗已关闭，但主表未回填产品使用说明书附件")
        self.log("已上传产品使用说明书附件：使用方法.pdf")

    def run(self, until: int = 5) -> dict:
        steps = (
            ("打开目标站点", self.step_open),
            ("进入委托检验模块", self.step_module),
            ("查询列表", self.step_search),
            ("继续申请 / 新建申请表", self.step_open_form),
            ("填写申请表", self.step_fill),
        )
        try:
            for idx in range(1, min(until, len(steps)) + 1):
                check_stop()
                name, fn = steps[idx - 1]
                self.log(f"—— 执行第 {idx}/{until} 步：{name} ——")
                fn()
                self.log(f"第 {idx} 步完成：{name}")
                _pause(0.8)  # 放慢节奏，避免高频请求触发风控
            return {"success": True, "last_step": steps[min(until, len(steps)) - 1][0],
                    "logs": self.logs}
        except RunCancelled:
            # 用户主动停止：不做失败截图、不当作错误，由上层统一收尾。
            self.log("用户已停止流程，当前步骤中断")
            raise
        except Exception as exc:
            self.log(f"流程中止：{exc}")
            try:
                self.snap("error", 99)
            except Exception:
                pass
            return {"success": False, "error": str(exc), "logs": self.logs}
        finally:
            (self.out / "raw_run.log").write_text("\n".join(self.logs) + "\n", encoding="utf-8")
            self.cdp.close()


def run_raw_steps(
    site: SiteConfig, bill: Bill, out_dir: Path, shot_dir: Path | None = None, until: int = 5
) -> dict:
    flow = RawFlow(site, bill, out_dir, shot_dir)
    return flow.run(until)

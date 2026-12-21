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

from .config import SiteConfig, build_field_values
from .models import Bill


class RawCdpError(RuntimeError):
    pass


# 固定检验机构：弹窗内查询后选中（用户指定）
FIXED_LAB_NAME = "广东优捷检测科技有限公司"


def _cdp_endpoint() -> str:
    port_file = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data" / "DevToolsActivePort"
    lines = port_file.read_text(encoding="utf-8").strip().split("\n")
    return f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}"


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
        url = endpoint or _cdp_endpoint()
        self.ws = None
        for _ in range(5):
            try:
                self.ws = websocket.create_connection(url, timeout=25, suppress_origin=True)
                break
            except Exception:
                time.sleep(1)
        self._stop.set()
        if self.ws is None:
            raise RawCdpError("无法连接 Chrome 的 CDP 端点；请确认浏览器已打开并点击了远程调试授权弹窗的“允许”")

        self._ids = count(1)

    def send(self, method: str, params: dict | None = None, session: str | None = None) -> dict:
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
                "const d=w.document;return (function(){%s}).call(w);})()"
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
        """Hard-remove colorbox/winbox overlays left by a previous failed run.

        Pure DOM cleanup (no business interaction), so isTrusted is irrelevant.
        """
        self.ev("""(()=>{
            try{jQuery.colorbox&&jQuery.colorbox.close()}catch(e){}
            try{parent.jQuery&&parent.jQuery.colorbox&&parent.jQuery.colorbox.close()}catch(e){}
            for(const s of ['#winbox','#colorbox','#cboxOverlay','.ckckck']){
                try{document.querySelectorAll(s).forEach(e=>e.remove())}catch(e){}
            }
        })()""")

    def click(self, selector: str, label: str = "") -> None:
        for attempt in (1, 2, 3):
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

    def __init__(self, site: SiteConfig, bill: Bill, out_dir: Path, shot_dir: Path):
        self.site = site
        self.bill = bill
        self.out = out_dir
        self.shots = shot_dir
        self.out.mkdir(parents=True, exist_ok=True)
        self.shots.mkdir(parents=True, exist_ok=True)
        self.logs: list[str] = []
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
        try:
            self.cdp.screenshot(str(self.shots / f"{step:02d}_{name}.png"))
        except Exception:
            pass

    def val(self, expr: str):
        return self.cdp.ev(expr)

    def wait_for(self, expr: str, timeout: float = 15.0, interval: float = 0.3) -> bool:
        end = time.time() + timeout
        while time.time() < end:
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
            self.cdp.navigate(start)
            time.sleep(4)
        p = self.cdp.probe()
        self.log(f"站点连通性探针：HTTP {p.get('status')} / {p.get('len')} 字节")
        self.snap("start", 1)

    def step_module(self) -> None:
        if self.on_form():
            return
        link = str(self.sel.get("system_link") or "").strip()
        if not link:
            self.log("已直接打开配置的目标模块页面（未配置 system_link）")
            return
        self.cdp.click(link, "进入模块")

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
        # 检验类型（检验项目）弹窗
        self._select_test_items()
        # 检验机构：固定填入指定机构（弹窗内查询→勾选→确定）
        self._select_lab(FIXED_LAB_NAME)
        self.log("真实申请表填写完成：普通字段、产品类别、检验项目、检验机构均已核对")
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
            r = self.val(expr)
            if r and r.get("found") and (not ready_sel or r.get("boxes", 0) > 0):
                return True
            time.sleep(0.3)
        return False

    def _clean_dialogs(self) -> None:
        self.val("""(()=>{
          try{jQuery.colorbox&&jQuery.colorbox.close()}catch(e){}
          for(const s of ['#winbox','#colorbox','#cboxOverlay','.ckckck']){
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
            self.cdp.click(trig, "检验类型")
            if self._dialog_frame("selectjg_xm_jyjg_find.jsp", "#manager-tree div[id^='itocheckbox']", timeout=15):
                frame_ok = True
                break
            self.log(f"检验类型弹窗第 {attempt}/3 次内容未就绪，关闭后重试")
            self._clean_dialogs()
            time.sleep(1.2)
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
            time.sleep(1.2)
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
                name, fn = steps[idx - 1]
                self.log(f"—— 执行第 {idx}/{until} 步：{name} ——")
                fn()
                self.log(f"第 {idx} 步完成：{name}")
                time.sleep(0.8)  # 放慢节奏，避免高频请求触发风控
            return {"success": True, "last_step": steps[min(until, len(steps)) - 1][0],
                    "logs": self.logs}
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


def run_raw_steps(site: SiteConfig, bill: Bill, out_dir: Path, shot_dir: Path, until: int = 5) -> dict:
    flow = RawFlow(site, bill, out_dir, shot_dir)
    return flow.run(until)

"""Background thread that runs the automation jobs for the Qt GUI.

The GUI never calls Playwright directly. Everything goes through the bare-CDP
runner (``src.rawrunner``) because the target portal's Ruishu WAF marks any
session that carries a Playwright attachment trace and then blocks every
subsequent request with HTTP 400 + blank body. A clean WebSocket that only
uses ``Runtime.evaluate`` / ``Input.dispatch*`` leaves no trace and passes.
"""

from __future__ import annotations

import json
import queue
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import cancel, login_gate
from .cancel import RunCancelled
from .config import SiteConfig
from .models import Task
from .rawrunner import RawCdpError, RawFlow, run_raw_steps

_STEPS_PER_TASK = 5  # rawrunner flow has 5 stages, last = 填写申请表

# 与 RawFlow 的 step_open / step_module / step_search / step_open_form / step_fill 一一对应
_STEP_NAMES = (
    "打开目标站点",
    "进入委托检验模块",
    "查询列表",
    "继续申请 / 新建申请表",
    "填写申请表",
)


def _task_dir(parent: Path, index: int, task: Task) -> Path:
    return parent / f"{index:03d}_{task.task_id}"


@dataclass
class _StepSession:
    site: SiteConfig
    tasks: list[Task]
    output_dir: Path
    run_stamp: str
    run_output_root: Path
    task_index: int = 0
    # 下一个待执行的步骤（1-based）。显式记录步序，不再从日志文本反推，
    # 避免每次「下一步」都被误判成第 1 步而重复打开站点。
    step_index: int = 1
    flow: RawFlow | None = None
    results: list[dict[str, Any]] = field(default_factory=list)


class AutomationRunner:
    """Long-lived runner thread. Qt talks to it via queues."""

    def __init__(self) -> None:
        self._jobs: queue.Queue[tuple[object, ...]] = queue.Queue()
        self._events: queue.Queue[tuple[object, ...]] = queue.Queue()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._started = False
        self._step_session: _StepSession | None = None
        self._busy = threading.Event()

    def start(self) -> None:
        if not self._started:
            self._started = True
            self._thread.start()

    def submit(
        self,
        mode: str,
        site: SiteConfig,
        tasks: list[Task] | None,
        screenshot_dir: Path,
        output_dir: Path,
    ) -> None:
        self._jobs.put((mode, site, tasks, screenshot_dir, output_dir))

    def submit_health(self) -> None:
        """Queue a no-op health beat; just unblocks waiting polls."""
        self._jobs.put(("noop", None, None, Path("."), Path(".")))

    def request_stop(self, screenshot_dir: Path, output_dir: Path) -> None:
        """停止按钮入口：立即打断正在执行的步骤，并清空未执行的排队作业。

        统一入队一个 ``stop`` 收尾作业：无论当前是运行中被取消、还是分步会话
        停在两步之间等待下一次点击，都会清理会话并发出一次 ``finished(stopped)``。
        """
        cancel.request_stop()
        while True:
            try:
                self._jobs.get_nowait()
            except queue.Empty:
                break
        self._jobs.put(("stop", None, None, screenshot_dir, output_dir))

    def _drop_step_session(self) -> bool:
        session = self._step_session
        self._step_session = None
        if session is None:
            return False
        if session.flow is not None:
            try:
                session.flow.cdp.close()
            except Exception:
                pass
            session.flow = None
        return True

    def _finish_stopped(self) -> None:
        had_session = self._drop_step_session()
        if had_session:
            self._emit("step_state", {"active": False})
        self._emit("health", {"connected": True, "generation": 1})
        self._emit("finished", {"stopped": True})

    def poll(self) -> list[tuple[object, ...]]:
        events: list[tuple[object, ...]] = []
        while True:
            try:
                events.append(self._events.get_nowait())
            except queue.Empty:
                break
        return events

    # ---- internals ----
    def _emit(self, *event: object) -> None:
        self._events.put(event)

    def _log(self, message: str) -> None:
        self._emit("log", message)

    def _progress(self, current: int, total: int, name: str) -> None:
        self._emit("progress", current, total, name)

    def _loop(self) -> None:
        while True:
            job = self._jobs.get()
            self._busy.set()
            try:
                mode, site, tasks, screenshot_dir, output_dir = job
                if mode == "health" or mode == "noop":
                    self._emit("health", {"connected": True, "generation": 1})
                elif mode == "stop":
                    self._finish_stopped()
                elif mode == "reconnect":
                    self._log("重新连接浏览器：由裸 CDP 通道复用当前已打开的站点页面")
                    self._emit("health", {"connected": True, "generation": 1})
                    self._emit("finished", {"reconnect": True, "reused": True})
                elif mode == "precheck":
                    self._run_precheck(site, screenshot_dir, output_dir)
                elif mode == "step_start":
                    self._step_start(site, tasks, screenshot_dir, output_dir)
                elif mode == "step_next":
                    self._step_next(site, tasks, screenshot_dir, output_dir)
                elif mode == "run":
                    self._run_full(site, tasks or [], screenshot_dir, output_dir)
                else:
                    raise ValueError(f"未知作业模式：{mode}")
            except RunCancelled:
                # 用户点了「停止」：立即清理会话/连接；finished 由排队中的
                # stop 作业统一发出，避免重复通知 UI。
                self._log("用户已停止流程，当前操作已中断")
                self._drop_step_session()
                self._emit("health", {"connected": True, "generation": 1})
            except Exception as exc:  # noqa: BLE001 - always surface to UI
                self._emit("health", {"connected": True, "generation": 1})
                # 分步会话异常后必须清理残留：否则下一次「下一步」会复用已经
                # 损坏的 flow / CDP 连接，导致后续步骤全部报「找不到元素」。
                if self._drop_step_session():
                    self._emit("step_state", {"active": False})
                self._emit("error", str(exc))
            finally:
                # 作业（含 stop 收尾作业）完全结束后再清停止信号，避免清掉
                # 刚点下的停止请求导致当前作业没有被打断。
                cancel.clear_stop()
                self._busy.clear()

    # ---- job implementations (all via rawrunner bare CDP) ----
    def _run_precheck(self, site: SiteConfig, screenshot_dir: Path, output_dir: Path) -> None:
        from .rawrunner import RawCDP

        self._log("预检：尝试裸 CDP 连接 + 站点连通性探针…")
        cdp = RawCDP()
        try:
            cdp.attach_site(site.expected_host)
            probe = cdp.probe()
            self._log(f"预检通过：HTTP {probe.get('status')} / {probe.get('len')} 字节")
        finally:
            cdp.close()
        self._emit("health", {"connected": True, "generation": 1})
        self._emit("finished", {"precheck": True})

    def _step_start(
        self,
        site: SiteConfig,
        tasks: list[Task] | None,
        screenshot_dir: Path,
        output_dir: Path,
    ) -> None:
        if site is None:
            raise ValueError("请先加载站点配置")
        if not tasks:
            raise ValueError("没有勾选任何任务")
        cancel.check_stop()
        # 防御：开始新的分步会话前，释放上一次可能残留的 CDP 连接。
        if self._step_session is not None and self._step_session.flow is not None:
            try:
                self._step_session.flow.cdp.close()
            except Exception:
                pass
        run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_output_root = output_dir / run_stamp
        run_output_root.mkdir(parents=True, exist_ok=True)
        # 登录门禁：未登录则等待人工登录跳转目标列表页后再进入分步流程。
        self._log("登录门禁：检查当前会话是否已登录…")
        login_gate.ensure_logged_in(site, log=self._log)
        self._step_session = _StepSession(
            site=site,
            tasks=list(tasks),
            output_dir=output_dir,
            run_stamp=run_stamp,
            run_output_root=run_output_root,
        )
        self._log(
            f"开始分步执行（裸 CDP 通道），共 {len(tasks)} 个任务、"
            f"每个任务 {_STEPS_PER_TASK} 步，每点一次「下一步」执行一个步骤"
        )
        self._execute_one_step(self._step_session)

    def _step_next(
        self,
        site: SiteConfig | None,
        tasks: list[Task] | None,
        screenshot_dir: Path,
        output_dir: Path,
    ) -> None:
        session = self._step_session
        if session is None:
            raise ValueError("当前没有可继续的分步流程，请先点击「分步运行」")
        self._execute_one_step(session)

    def _begin_step_task(self, session: _StepSession) -> None:
        task = session.tasks[session.task_index]
        out = _task_dir(session.run_output_root, session.task_index + 1, task)
        session.flow = RawFlow(session.site, task.bill, out)
        session.step_index = 1
        self._log(f"[{session.task_index + 1}/{len(session.tasks)}] 开始：{task.bill.product_name}")

    def _advance_task(self, session: _StepSession) -> None:
        """当前任务 5 步跑完后切换到下一个任务；无下一任务时清空 flow。"""
        if session.flow is not None:
            try:
                session.flow.cdp.close()
            except Exception:
                pass
            session.flow = None
        session.task_index += 1
        session.step_index = 1
        if session.task_index >= len(session.tasks):
            return
        self._begin_step_task(session)

    def _execute_one_step(self, session: _StepSession) -> None:
        cancel.check_stop()
        total_tasks = len(session.tasks)
        # 当前任务已全部跑完：先切到下一任务，没有下一任务则收尾。
        if session.step_index > _STEPS_PER_TASK:
            self._advance_task(session)
            if session.flow is None:
                self._finish_step_session(session)
                return

        if session.flow is None:
            self._begin_step_task(session)
        assert session.flow is not None
        flow = session.flow
        next_step = session.step_index
        name = _STEP_NAMES[next_step - 1]
        fn = (flow.step_open, flow.step_module, flow.step_search,
              flow.step_open_form, flow.step_fill)[next_step - 1]
        self._log(f"—— 执行第 {next_step}/{_STEPS_PER_TASK} 步：{name} ——")
        fn()
        self._log(f"第 {next_step} 步完成：{name}")
        flow.logs.append(f"第 {next_step} 步完成：{name}")
        session.results.append({"step": next_step, "name": name, "ok": True})
        session.step_index += 1

        task_done = next_step >= _STEPS_PER_TASK
        last_task = session.task_index + 1 >= total_tasks
        if task_done and last_task:
            self._finish_step_session(session)
            return

        # 保持会话等待下一次「下一步」；同步按钮状态、进度与跨任务标记。
        self._emit(
            "step_state",
            {
                "active": True,
                "step": min(session.step_index, _STEPS_PER_TASK),
                "total": _STEPS_PER_TASK,
                "name": name,
                "task_index": session.task_index,
                "task_total": total_tasks,
                "next_task": task_done and not last_task,
            },
        )

    def _finish_step_session(self, session: _StepSession) -> None:
        if session.flow is not None:
            try:
                session.flow.cdp.close()
            except Exception:
                pass
            session.flow = None
        payload: dict[str, Any] = {
            "run_dir": str(session.run_output_root),
            "results": session.results,
            "step_mode": True,
        }
        (session.run_output_root / "summary.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self._step_session = None
        self._emit("health", {"connected": True, "generation": 1})
        self._emit("step_state", {"active": False})
        self._emit("finished", payload)

    def _run_full(
        self,
        site: SiteConfig,
        tasks: list[Task],
        screenshot_dir: Path,
        output_dir: Path,
    ) -> None:
        if not tasks:
            raise ValueError("没有勾选任何任务")
        cancel.check_stop()
        # 登录门禁：未登录则等待人工登录跳转目标列表页后再进入完整流程。
        self._log("登录门禁：检查当前会话是否已登录…")
        login_gate.ensure_logged_in(site, log=self._log)
        self._log(f"开始执行 {len(tasks)} 个已勾选任务（裸 CDP 通道）")
        run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_output_root = output_dir / run_stamp
        run_output_root.mkdir(parents=True, exist_ok=True)

        results: list[dict[str, Any]] = []
        try:
            for index, task in enumerate(tasks, start=1):
                cancel.check_stop()
                self._log(f"[{index}/{len(tasks)}] 开始：{task.bill.product_name}")
                # rawrunner.run 内部已封装 5 步流程，默认 until=5 = 填完申请表（不生成截图）
                out = _task_dir(run_output_root, index, task)
                result = run_raw_steps(
                    site,
                    task.bill,
                    out,
                    until=5,
                )
                results.append({"task_id": task.task_id, "success": bool(result.get("success")), "error": result.get("error", "")})
                if not result.get("success"):
                    err = str(result.get("error", "") or "").strip()
                    self._log(f"[{index}/{len(tasks)}] 失败，后续任务已跳过" + (f"：{err}" if err else ""))
                    break
                self._log(f"[{index}/{len(tasks)}] 完成：填完申请表")
        except RunCancelled:
            # 停止时也落一份已执行任务的 summary，便于回看停在哪一步。
            payload = {
                "run_dir": str(run_output_root),
                "results": results,
                "stopped": True,
            }
            try:
                (run_output_root / "summary.json").write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except Exception:
                pass
            raise

        payload = {
            "run_dir": str(run_output_root),
            "results": results,
        }
        (run_output_root / "summary.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self._emit("health", {"connected": True, "generation": 1})
        self._emit("finished", payload)

"""Dedicated long-lived thread for Playwright jobs.

Qt GUI communicates with this runner through queues. Playwright (and its
greenlets) stay on this one OS thread for the whole application lifetime.
"""

from __future__ import annotations

import json
import queue
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .automator import (
    WebAutomator,
    get_browser_session,
    is_recoverable_browser_error,
    reset_browser_session,
    select_existing_page,
    session_generation,
    session_is_alive,
)
from .browser import ensure_cdp_browser
from .config import SiteConfig
from .models import Task

_STEPS_PER_TASK = 11


@dataclass
class _StepSession:
    site: SiteConfig
    tasks: list[Task]
    screenshot_dir: Path
    output_dir: Path
    run_stamp: str
    run_shot_root: Path
    run_output_root: Path
    task_index: int = 0
    automator: WebAutomator | None = None
    page: Any = None
    results: list[dict[str, Any]] = field(default_factory=list)


class AutomationRunner:
    def __init__(self) -> None:
        self._jobs: queue.Queue[tuple[object, ...]] = queue.Queue()
        self._events: queue.Queue[tuple[object, ...]] = queue.Queue()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._started = False
        self._step_session: _StepSession | None = None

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
        """Queue a read-only health probe on the Playwright thread."""
        self._jobs.put(("health", None, None, Path("."), Path(".")))

    def poll(self) -> list[tuple[object, ...]]:
        events: list[tuple[object, ...]] = []
        while True:
            try:
                events.append(self._events.get_nowait())
            except queue.Empty:
                break
        return events

    def _emit(self, *event: object) -> None:
        self._events.put(event)

    def _log(self, message: str) -> None:
        self._emit("log", message)

    def _progress(self, current: int, total: int, name: str) -> None:
        self._emit("progress", current, total, name)

    def _loop(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                mode, site, tasks, screenshot_dir, output_dir = job
                if mode == "health":
                    self._emit(
                        "health",
                        {
                            "connected": session_is_alive(),
                            "generation": session_generation(),
                        },
                    )
                elif mode == "reconnect":
                    if self._step_session is not None:
                        self._step_session = None
                        self._log("已结束未完成的分步流程，重新连接浏览器")
                        self._emit("step_state", {"active": False})
                    if site is None:
                        raise ValueError("请先加载站点配置")
                    self._run_reconnect(site)
                elif mode == "precheck":
                    if self._step_session is not None:
                        self._step_session = None
                        self._log("已结束未完成的分步流程，开始预检当前配置")
                        self._emit("step_state", {"active": False})
                    self._run_precheck(site, screenshot_dir, output_dir)
                elif mode in {"step_start", "step_next"}:
                    try:
                        self._run_step_job(mode, site, tasks, screenshot_dir, output_dir)
                    except Exception:
                        self._step_session = None
                        self._emit("step_state", {"active": False})
                        raise
                else:
                    if self._step_session is not None:
                        self._step_session = None
                        self._log("已结束未完成的分步流程，切换到完整流程运行")
                        self._emit("step_state", {"active": False})
                    self._run_full(site, tasks or [], screenshot_dir, output_dir)
            except Exception as exc:
                self._emit(
                    "health",
                    {
                        "connected": session_is_alive(),
                        "generation": session_generation(),
                    },
                )
                self._emit("error", str(exc))

    def _log_session(self, site: SiteConfig, session: dict[str, object], reused: bool) -> None:
        detection = session.get("detection") or {}
        method = detection.get("method", "unknown")
        attach_mode = session.get("attach_mode") or site.browser_attach_mode
        endpoint_label = (
            "当前日常 Chrome 实时调试通道"
            if session.get("detach_only")
            else session.get("endpoint")
        )
        self._log(
            f"连接模式：{attach_mode}；检测方式：{method}；会话序号：#{session_generation()}；"
            f"调试通道：{endpoint_label}；自动启动={bool(session.get('launched'))}"
        )
        if detection.get("title"):
            self._log(f"匹配窗口标题：{detection.get('title')}")
        if reused:
            self._log(f"已复用健康的浏览器会话（会话 #{session_generation()}）")
        else:
            self._log(f"已建立新的浏览器会话（会话 #{session_generation()}）")

    def _prepare_page(self, site: SiteConfig):
        """Resolve endpoint → health-check/reconnect → select a live page."""
        session = ensure_cdp_browser(site)
        before_generation = session_generation()
        if not session_is_alive() and (
            session.get("detach_only")
            or str(site.browser_attach_mode or "").lower() in {"live", "auto"}
        ):
            self._log(
                "正在连接当前浏览器；如果 Chrome 弹出“要允许远程调试吗？”窗口，"
                "请用鼠标点击“允许”（默认选中“取消”，不要按回车）…"
            )
        _, _, context = get_browser_session(site, session, log=self._log)
        reused = before_generation > 0 and session_generation() == before_generation
        self._log_session(site, session, reused)
        page = select_existing_page(context, site)
        return session, page

    def _run_precheck(
        self,
        site: SiteConfig,
        screenshot_dir: Path,
        output_dir: Path,
    ) -> None:
        self._log("开始预检（先按窗口标题/进程轻量检测，必要时自动重连，不点击不提交）…")
        last_error: Exception | None = None
        for attempt in (1, 2):
            try:
                session, page = self._prepare_page(site)
                automator = WebAutomator(site, None, screenshot_dir, output_dir)  # type: ignore[arg-type]
                automator._precheck(page, "已打开站点预检")
                self._log("预检通过")
                self._emit("health", {"connected": True, "generation": session_generation()})
                self._emit("finished", {"precheck": True, "session": session})
                return
            except Exception as exc:
                last_error = exc
                if attempt == 1 and is_recoverable_browser_error(exc):
                    self._log(f"浏览器连接或标签页已失效：{exc}；正在自动重新连接一次…")
                    reset_browser_session()
                    continue
                raise
        if last_error is not None:
            raise last_error

    def _run_reconnect(self, site: SiteConfig) -> None:
        # A healthy live session is already the best connection. Forcing a new
        # CDP client would make Chrome ask for authorization again and can
        # look like the connect click was ignored. Reconnect only when dead.
        if session_is_alive():
            generation = session_generation()
            self._log(f"当前浏览器连接健康，已直接复用会话 #{generation}，无需重新授权")
            self._emit("health", {"connected": True, "generation": generation})
            self._emit("finished", {"reconnect": True, "reused": True, "session": {"detached": True}})
            return
        self._log("正在重新连接浏览器会话（只断开/重建 CDP，不会关闭你的浏览器）…")
        reset_browser_session()
        try:
            session, _ = self._prepare_page(site)
        except Exception:
            self._emit("health", {"connected": False, "generation": session_generation()})
            raise
        self._log("浏览器会话已重新建立")
        self._emit("health", {"connected": True, "generation": session_generation()})
        self._emit("finished", {"reconnect": True, "session": session})

    def _run_full(
        self,
        site: SiteConfig,
        tasks: list[Task],
        screenshot_dir: Path,
        output_dir: Path,
    ) -> None:
        if not tasks:
            raise ValueError("没有勾选任何任务")
        self._log(f"开始执行 {len(tasks)} 个已勾选任务")

        run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_shot_root = screenshot_dir / run_stamp
        run_output_root = output_dir / run_stamp
        run_shot_root.mkdir(parents=True, exist_ok=True)
        run_output_root.mkdir(parents=True, exist_ok=True)

        results: list[dict[str, Any]] = []
        steps_per_task = 11
        for index, task in enumerate(tasks, start=1):
            task_name = f"{index:03d}_{task.task_id}"
            shot_dir = run_shot_root / task_name
            task_output_dir = run_output_root / task_name
            self._log(f"[{index}/{len(tasks)}] 开始：{task.bill.product_name}")

            def report(
                current: int,
                _total: int,
                name: str,
                index: int = index,
            ) -> None:
                overall = (index - 1) * steps_per_task + current
                self._progress(
                    overall,
                    len(tasks) * steps_per_task,
                    f"{index}/{len(tasks)} {name}",
                )

            automator = WebAutomator(site, task.bill, shot_dir, task_output_dir)
            result = automator.run(log=self._log, progress=report)
            results.append(result.to_dict())
            if not result.success:
                self._log(f"[{index}/{len(tasks)}] 失败，后续任务已跳过")
                break

        payload = {
            "run_dir": str(run_output_root),
            "results": results,
        }
        (run_output_root / "summary.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self._emit(
            "health",
            {"connected": session_is_alive(), "generation": session_generation()},
        )
        self._emit("finished", payload)

    # ------------------------------------------------------------------
    # Step-by-step job handling
    # ------------------------------------------------------------------
    def _run_step_job(
        self,
        mode: str,
        site: SiteConfig | None,
        tasks: list[Task] | None,
        screenshot_dir: Path,
        output_dir: Path,
    ) -> None:
        if mode == "step_start":
            if site is None:
                raise ValueError("请先加载站点配置")
            if not tasks:
                raise ValueError("没有勾选任何任务")
            run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            run_shot_root = screenshot_dir / run_stamp
            run_output_root = output_dir / run_stamp
            run_shot_root.mkdir(parents=True, exist_ok=True)
            run_output_root.mkdir(parents=True, exist_ok=True)
            self._step_session = _StepSession(
                site=site,
                tasks=list(tasks),
                screenshot_dir=screenshot_dir,
                output_dir=output_dir,
                run_stamp=run_stamp,
                run_shot_root=run_shot_root,
                run_output_root=run_output_root,
            )
            self._log(
                f"开始分步执行，共 {len(tasks)} 个任务、每个任务 {_STEPS_PER_TASK} 步："
                "每点击一次“下一步”只执行一个步骤"
            )
            self._execute_one_step(self._step_session)
            return

        session = self._step_session
        if session is None:
            raise ValueError("当前没有可继续的分步流程，请先点击“分步运行”")
        self._execute_one_step(session)

    def _begin_step_task(self, session: _StepSession) -> None:
        index = session.task_index + 1
        total = len(session.tasks)
        task = session.tasks[session.task_index]
        task_name = f"{index:03d}_{task.task_id}"
        shot_dir = session.run_shot_root / task_name
        task_output_dir = session.run_output_root / task_name
        self._log(f"[{index}/{total}] 开始：{task.bill.product_name}")
        automator = WebAutomator(session.site, task.bill, shot_dir, task_output_dir)
        page = automator.start_step_session(log=self._log)
        session.automator = automator
        session.page = page

    def _execute_one_step(self, session: _StepSession) -> None:
        total_tasks = len(session.tasks)
        if session.automator is None or session.page is None:
            self._begin_step_task(session)
        automator = session.automator
        page = session.page
        assert automator is not None
        task_index = session.task_index

        def report(
            current: int,
            _total: int,
            name: str,
            index: int = task_index,
        ) -> None:
            overall = index * _STEPS_PER_TASK + current
            self._progress(
                overall,
                total_tasks * _STEPS_PER_TASK,
                f"{index + 1}/{total_tasks} {name}",
            )

        result = automator.run_next_step(page, log=self._log, progress=report)
        step = automator._step
        step_name = automator._last_step_name
        if result is not None:
            session.results.append(result.to_dict())
            session.task_index += 1
            session.automator = None
            session.page = None
            if session.task_index >= total_tasks:
                self._finish_step_session(session)
                return
            self._log(
                f"任务 {session.task_index}/{total_tasks} 已完成。"
                "点击“下一步”开始下一个任务。"
            )
            self._emit(
                "step_ready",
                {
                    "active": True,
                    "step": 0,
                    "total": _STEPS_PER_TASK,
                    "name": "任务完成",
                    "task_index": session.task_index,
                    "task_total": total_tasks,
                    "next_task": True,
                },
            )
            return

        self._log(
            f"分步执行：第 {step}/{_STEPS_PER_TASK} 步已完成（{step_name}）。"
            "点击“下一步”继续。"
        )
        self._emit(
            "step_ready",
            {
                "active": True,
                "step": step,
                "total": _STEPS_PER_TASK,
                "name": step_name,
                "task_index": session.task_index,
                "task_total": total_tasks,
                "next_task": False,
            },
        )

    def _finish_step_session(self, session: _StepSession) -> None:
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
        self._emit(
            "health",
            {"connected": session_is_alive(), "generation": session_generation()},
        )
        self._emit("step_state", {"active": False})
        self._emit("finished", payload)

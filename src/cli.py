"""Command-line step runner for the packaged exe.

Default entry point stays the PyQt6 GUI. Passing ``--step-until`` runs the
same step engine as the GUI's "分步运行" button without showing a window, so
the packaged exe can be driven to an exact stage (e.g. 5 = 填完申请表).

All clicks go through WebAutomator -> cdp_click_locator (trusted CDP input).
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

# Flow stages (1-based): 1 打开目标站点, 2 进入委托检验模块, 3 查询列表,
# 4 继续申请/新建申请表, 5 填写申请表, 6 生成说明书PDF, ...
STEP_FILL_FORM = 5


def project_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _parse(argv: list[str]) -> dict[str, Any]:
    root = project_root()
    # 默认数据源：优先新版批量导入模板（一行一个产品，按行数循环填写）
    default_excel = root / "data" / "委托数据导入模板.xlsx"
    if not default_excel.is_file():
        default_excel = root / "data" / "药监委托单.xls"
    options: dict[str, Any] = {
        # 默认使用写死在代码里的内置配置，不再需要配置文件；显式 --config 才读文件。
        "config": None,
        "excel": default_excel,
        "until": STEP_FILL_FORM,
        "task_index": 0,
        "task_index_explicit": False,
        "log": root / "output" / "cli_step_run.log",
        # 默认走纯裸 CDP 通道：站点的瑞数 WAF 会检测 Playwright 的
        # connect_over_cdp 附着并拦截整个会话（HTTP 400 空白）。
        "raw": True,
    }
    alias = {"--task": "--task-index", "--step-until": "--until"}
    i = 0
    while i < len(argv):
        raw = argv[i]
        arg, eq_value = (raw.split("=", 1) + [None])[:2] if "=" in raw else (raw, None)
        arg = alias.get(arg, arg)
        if arg == "--playwright":  # 显式回退到旧通道（调试用）
            options["raw"] = False
            i += 1
            continue
        known = {"--config", "--excel", "--log", "--until", "--task-index"}
        if arg in known:
            value = eq_value if eq_value is not None else (argv[i + 1] if i + 1 < len(argv) else None)
            if value is None:
                i += 1
                continue
            key = arg.lstrip("-").replace("-", "_")
            options[key] = int(value) if key in {"until", "task_index"} else Path(value)
            if key == "task_index":
                options["task_index_explicit"] = True
            i += 1 if eq_value is not None else 2
        else:
            i += 1
    return options


def run_steps(argv: list[str] | None = None) -> int:
    from .automator import WebAutomator
    from .config import SiteConfig
    from .excel_loader import load_tasks

    opts = _parse(list(argv if argv is not None else sys.argv[1:]))
    root = project_root()
    log_path: Path = opts["log"]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []

    def log(message: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
        lines.append(line)
        try:
            print(line, flush=True)
        except Exception:
            pass
        try:
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:
            pass

    config_path: Path | None = opts["config"]
    excel_path: Path = opts["excel"]
    if config_path is None:
        log("配置：内置默认配置（无需配置文件）")
    else:
        log(f"配置：{config_path}")
    log(f"数据源：{excel_path}")
    if config_path is not None and not config_path.is_file():
        log(f"错误：配置文件不存在 {config_path}")
        return 2
    if not excel_path.is_file():
        log(f"错误：Excel 不存在 {excel_path}")
        return 2

    site = SiteConfig.builtin_default() if config_path is None else SiteConfig.load(config_path)
    log(f"站点：{site.name}；CDP 原生点击 = {getattr(site, 'real_mouse_click', True)}")
    tasks = load_tasks(excel_path)
    if not tasks:
        log("错误：Excel 中没有可执行的任务")
        return 2
    idx = int(opts["task_index"])
    if idx >= len(tasks):
        log(f"错误：任务序号 {idx} 超出范围（共 {len(tasks)} 个）")
        return 2
    # 显式 --task-index 只执行该行；默认按 Excel 行数循环全部任务，
    # 每行把申请表重新填写一遍（当前流程只填写、不提交）。
    if opts.get("task_index_explicit"):
        selected = [(idx, tasks[idx])]
    else:
        selected = list(enumerate(tasks))
    log(f"待执行：{len(selected)}/{len(tasks)} 行（每行填写一遍申请表，不提交）")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    until = max(1, min(int(opts["until"]), 11))
    if opts.get("raw", True):
        # 纯裸 CDP 通道（默认）：不注入 Playwright utility world，瑞数 WAF 放行。
        from .rawrunner import run_raw_steps

        log("连接模式：纯裸 CDP（不附着 Playwright，所有点击 isTrusted=true）")
        # 登录门禁：未登录则等待人工登录跳转目标列表页后再进入业务步骤。
        from . import login_gate

        login_gate.ensure_logged_in(site, log=log)
        overall_ok = True
        for pos, (task_no, task) in enumerate(selected, start=1):
            log(f"[{pos}/{len(selected)}] 任务 {task_no + 1}/{len(tasks)}：{task.task_id} / {task.bill.product_name}")
            out_dir = root / "output" / f"cli_{stamp}" / f"{task_no + 1:03d}_{task.task_id}"
            out_dir.mkdir(parents=True, exist_ok=True)
            # 已关闭截图：不再创建 screenshots 目录
            result = run_raw_steps(site, task.bill, out_dir, until=until)
            lines.extend(result.get("logs", []))
            try:
                log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            except Exception:
                pass
            summary = {
                "mode": "cli_raw_cdp",
                "until_step": until,
                "task_index": task_no,
                "task_id": task.task_id,
                "success": result.get("success"),
                "error": result.get("error", ""),
                "output_dir": str(out_dir),
                "logs": result.get("logs", []),
            }
            (out_dir / "cli_summary.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if result.get("success"):
                log(f"[{pos}/{len(selected)}] 完成：已执行到第 {until} 步（填完申请表，不提交）")
            else:
                overall_ok = False
                log(f"[{pos}/{len(selected)}] 执行失败：{result.get('error')}")
                (out_dir / "cli_error.json").write_text(
                    json.dumps(
                        {"error": result.get("error"), "logs": result.get("logs", [])},
                        ensure_ascii=False, indent=2,
                    ),
                    encoding="utf-8",
                )
                log("后续行已跳过")
                break
        if overall_ok:
            log(f"全部完成：{len(selected)} 行数据各填写一遍，输出目录 output/cli_{stamp}/")
            return 0
        return 1

    # 旧 Playwright 调试通道（--playwright）：保持原有单任务分步行为。
    task = tasks[idx]
    log(f"任务 {idx + 1}/{len(tasks)}：{task.task_id} / {task.bill.product_name}")
    out_dir = root / "output" / f"cli_{stamp}" / f"{idx + 1:03d}_{task.task_id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    # 已关闭截图：沿用原构造函数签名，但不再创建 screenshots 目录
    shot_dir = root / "screenshots" / f"cli_{stamp}" / f"{idx + 1:03d}_{task.task_id}"

    auto = WebAutomator(site, task.bill, shot_dir, out_dir)
    try:
        page = auto.start_step_session(log=log)
        log(f"已连接浏览器，开始分步执行到第 {until} 步（填完申请表 = 第 {STEP_FILL_FORM} 步）")
        for step in range(1, until + 1):
            log(f"—— 执行第 {step}/{until} 步 ——")
            auto.run_next_step(page, log=log)
            log(f"第 {step} 步完成：{auto._last_step_name}")
            time.sleep(0.6)  # 放慢节奏，避免高频请求触发站点风控
        summary = {
            "mode": "cli_step",
            "until_step": until,
            "last_step": auto._last_step_name,
            "step": auto._step,
            "task": task.to_dict(),
            "screenshots": list(auto._screenshots),
            "output_dir": str(out_dir),
            "logs": lines,
        }
        (out_dir / "cli_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        log(f"完成：已分步执行到第 {until} 步（{auto._last_step_name}），未继续后续流程")
        log(f"输出目录：{out_dir}")
        return 0
    except Exception as exc:
        log(f"执行失败：{exc!r}")
        try:
            (out_dir / "cli_error.json").write_text(
                json.dumps({"error": str(exc), "logs": lines}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass
        return 1

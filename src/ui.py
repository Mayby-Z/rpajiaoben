"""PyQt6 GUI for the integrated configurable order tool."""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from PyQt6.QtCore import Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import (
    QCloseEvent,
    QDesktopServices,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QFontMetrics,
    QMouseEvent,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .cli import project_root
from .config import SiteConfig
from .excel_loader import ExcelFormatError, FormulaTableError, load_tasks
from .formula_parser import FormulaFormatError, parse_formula_sheets
from .models import FormulaSheet, Task
from .order_parser import (
    excel_to_batch_order_json,
    excel_to_order_json,
    is_batch_import_workbook,
    is_order_workbook,
)
from .runner import AutomationRunner

# Mirror runner._STEPS_PER_TASK so the progress bar stays in sync.
_STEPS_PER_TASK = 11

_EXCEL_SUFFIXES = {".xlsx", ".xlsm", ".xls"}


def _pick_excel(urls: list[QUrl]) -> tuple[Path | None, list[str]]:
    """Return the first local Excel file among dropped urls, plus the ignored names."""
    chosen: Path | None = None
    ignored: list[str] = []
    for url in urls:
        local = url.toLocalFile()
        candidate = Path(local) if local else None
        if (
            candidate is None
            or candidate.suffix.lower() not in _EXCEL_SUFFIXES
            or not candidate.is_file()
        ):
            ignored.append(candidate.name if candidate is not None else url.toString())
            continue
        if chosen is None:
            chosen = candidate
        else:
            ignored.append(candidate.name)
    return chosen, ignored


def _format_size(num: float) -> str:
    value = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def _elide(text: str, width: int) -> str:
    metrics = QFontMetrics(QFont("Microsoft YaHei UI", 10))
    return metrics.elidedText(text, Qt.TextElideMode.ElideMiddle, width)


_ZONE_STYLES = {
    "empty": """
        ExcelDropZone { background: #fafbfc; border: 2px dashed #c4cad4; border-radius: 10px; }
        ExcelDropZone:hover { background: #f3f6fb; border-color: #8fa3c7; }
    """,
    "hover": """
        ExcelDropZone { background: #eef4ff; border: 2px solid #2f6fed; border-radius: 10px; }
    """,
    "invalid": """
        ExcelDropZone { background: #fff5f5; border: 2px solid #d93025; border-radius: 10px; }
    """,
    "loaded": """
        ExcelDropZone { background: #f3faf5; border: 2px solid #cfe8d5; border-radius: 10px; }
        ExcelDropZone:hover { background: #ecf7ef; border-color: #1d7a3e; }
    """,
    "flash": """
        ExcelDropZone { background: #ecf7ef; border: 2px solid #1d7a3e; border-radius: 10px; }
    """,
}
_ZONE_TEXT = {
    # state: (title, hint, title color, hint color, badge text, badge bg)
    "empty": (
        "拖拽 Excel 到此处识别",
        "支持 .xlsx / .xls / .xlsm · 也可点击此处选择文件",
        "#1f2937",
        "#6b7280",
        "X",
        "#1d7a3e",
    ),
    "hover": (
        "松开鼠标即可识别",
        "松开后自动解析，并默认勾选全部任务",
        "#1d4ed8",
        "#1d4ed8",
        "↓",
        "#2f6fed",
    ),
    "invalid": (
        "不支持的文件类型",
        "请拖入 .xlsx / .xls / .xlsm 文件",
        "#b42318",
        "#b42318",
        "!",
        "#d93025",
    ),
    "loaded": ("", "", "#1f2937", "#6b7280", "✓", "#1d7a3e"),
    "flash": ("", "", "#1f2937", "#6b7280", "✓", "#1d7a3e"),
}

# 配方表接收区：与委托 Excel 区用同一套交互，配色换成青绿以示区分（更紧凑）。
_FORMULA_ZONE_STYLES = {
    "empty": """
        FormulaDropZone { background: #f8fbfa; border: 2px dashed #b9cfcb; border-radius: 10px; }
        FormulaDropZone:hover { background: #f0f7f6; border-color: #6fb3a8; }
    """,
    "hover": """
        FormulaDropZone { background: #e9f6f3; border: 2px solid #0f766e; border-radius: 10px; }
    """,
    "invalid": """
        FormulaDropZone { background: #fff5f5; border: 2px solid #d93025; border-radius: 10px; }
    """,
    "loaded": """
        FormulaDropZone { background: #f1faf7; border: 2px solid #bfe0d8; border-radius: 10px; }
        FormulaDropZone:hover { background: #e8f6f2; border-color: #0f766e; }
    """,
    "flash": """
        FormulaDropZone { background: #e3f4ef; border: 2px solid #0f766e; border-radius: 10px; }
    """,
}
_FORMULA_ZONE_TEXT = {
    # state: (title, hint, title color, hint color, badge text, badge bg)
    "empty": (
        "拖拽配方表到此处识别（.xls / .xlsx / .xlsm）",
        "填写申请表时点【编辑配方】会按此配方自动添加原料明细 · 也可点击此处选择文件",
        "#134e4a",
        "#5b7a75",
        "配",
        "#0f766e",
    ),
    "hover": (
        "松开鼠标即可识别配方",
        "松开后解析配方名称与原料明细，用于填写申请表【编辑配方】弹窗",
        "#0f766e",
        "#0f766e",
        "↓",
        "#0f766e",
    ),
    "invalid": (
        "不支持的文件类型",
        "请拖入 .xls / .xlsx / .xlsm 配方表",
        "#b42318",
        "#b42318",
        "!",
        "#d93025",
    ),
    "loaded": ("", "", "#1f2937", "#4b6b66", "✓", "#0f766e"),
    "flash": ("", "", "#1f2937", "#4b6b66", "✓", "#0f766e"),
}


class ExcelDropZone(QFrame):
    """Excel 接收区：拖入文件即识别，点击空白处仍可回退到文件对话框。

    只负责视觉状态与文件类型校验，解析与任务加载由 MainWindow 完成。
    子类通过覆盖 ``styles`` / ``texts`` / ``min_height`` 等类属性复用整套交互。
    """

    dropped = pyqtSignal(object)  # Path
    notice = pyqtSignal(str)
    clicked = pyqtSignal()

    styles = _ZONE_STYLES
    texts = _ZONE_TEXT
    min_height = 96
    padding = (18, 14, 18, 14)
    spacing = 14
    badge_size = 40
    title_px = 14
    badge_px = 18
    title_width = 560
    accept_text = " Excel 文件"
    tip = "把 Excel 文件拖到这里即可识别；也可以点击此处选择文件"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMinimumHeight(self.min_height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(self.tip)
        self._state = "empty"
        self._file_name = ""
        self._file_meta = ""

        outer = QHBoxLayout(self)
        outer.setContentsMargins(*self.padding)
        outer.setSpacing(self.spacing)
        self.badge = QLabel()
        self.badge.setFixedSize(self.badge_size, self.badge_size)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)
        text_col = QVBoxLayout()
        text_col.setSpacing(4)
        self.title = QLabel()
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        text_col.addWidget(self.title)
        text_col.addWidget(self.hint)
        outer.addLayout(text_col, 1)
        self._apply()

    # -- public -----------------------------------------------------------
    def set_loaded(self, path: Path) -> None:
        stat = path.stat()
        self._file_name = path.name
        self._file_meta = (
            f"{_format_size(stat.st_size)} · 修改于 "
            f"{datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M')} · 拖入新文件可替换"
        )
        self._set_state("flash")
        QTimer.singleShot(1200, self._end_flash)

    def reset(self) -> None:
        self._file_name = ""
        self._file_meta = ""
        self._set_state("empty")

    # -- internals --------------------------------------------------------
    def _end_flash(self) -> None:
        if self._state == "flash":
            self._set_state("loaded")

    def _set_state(self, state: str) -> None:
        self._state = state
        self._apply()

    def _apply(self) -> None:
        state = self._state
        title, hint, title_color, hint_color, badge_text, badge_bg = self.texts[state]
        if state in ("loaded", "flash"):
            title, hint = self._file_name, self._file_meta
        self.setStyleSheet(self.styles[state])
        self.title.setText(_elide(title, self.title_width))
        self.title.setStyleSheet(f"color: {title_color}; font-size: {self.title_px}px; font-weight: 600;")
        self.hint.setText(hint)
        self.hint.setStyleSheet(f"color: {hint_color}; font-size: 12px;")
        self.badge.setText(badge_text)
        self.badge.setStyleSheet(
            f"background: {badge_bg}; color: white; border-radius: 8px;"
            f"font-size: {self.badge_px}px; font-weight: 700;"
        )

    def revert(self) -> None:
        self._set_state("loaded" if self._file_name else "empty")

    # -- Qt events --------------------------------------------------------
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        path, _ = _pick_excel(event.mimeData().urls()) if event.mimeData().hasUrls() else (None, [])
        if path is not None:
            self._set_state("hover")
            event.acceptProposedAction()
        else:
            self._set_state("invalid")
            event.accept()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        event.acceptProposedAction()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self.revert()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        event.acceptProposedAction()
        path, ignored = (
            _pick_excel(event.mimeData().urls()) if event.mimeData().hasUrls() else (None, [])
        )
        if ignored:
            self.notice.emit(f"已忽略非{self.accept_text}：{'、'.join(ignored)}")
        if path is None:
            self._set_state("invalid")
            QTimer.singleShot(1500, self.revert)
            return
        self.dropped.emit(path)


class FormulaDropZone(ExcelDropZone):
    """配方表接收区：专门识别配方文件（.xls / .xlsx / .xlsm），更紧凑。"""

    styles = _FORMULA_ZONE_STYLES
    texts = _FORMULA_ZONE_TEXT
    min_height = 78
    padding = (18, 12, 18, 12)
    spacing = 12
    badge_size = 36
    title_px = 13
    badge_px = 16
    title_width = 640
    accept_text = "配方表文件"
    tip = "把配方表（.xls / .xlsx / .xlsm）拖到这里识别；也可以点击此处选择文件"

    def set_loaded_formula(self, path: Path, sheets: list[FormulaSheet]) -> None:
        """已识别配方：显示文件名 + 各配方名称与原料条数。"""
        stat = path.stat()
        self._file_name = path.name
        summary = "、".join(f"{sheet.name}（{len(sheet.rows)} 种原料）" for sheet in sheets)
        self._file_meta = f"{_format_size(stat.st_size)} · {len(sheets)} 个配方：{summary} · 拖入新文件可替换"
        self._set_state("flash")
        QTimer.singleShot(1200, self._end_flash)


@dataclass
class _Health:
    connected: bool = False
    generation: int = 0


class MainWindow(QMainWindow):
    def __init__(self, project_root: Path) -> None:
        super().__init__()
        self._root = project_root
        self._output_dir = project_root / "output"

        self._running = False
        self._step_active = False
        self._stopping = False
        self._poll_pending = False
        self._health_pending = False
        self._health_errors: list[str] = []

        # Playwright lives on one dedicated Python thread for the whole app.
        self._runner = AutomationRunner()
        self._runner.start()
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self.poll_runner)
        self._poll_timer.start(300)
        self._health_timer = QTimer(self)
        self._health_timer.timeout.connect(self.request_health)
        self._health_timer.start(15000)
        # 启动后立即回报一次连接状态，不必等首个 15s 心跳
        QTimer.singleShot(600, self.request_health)

        self._site: SiteConfig | None = None
        self._tasks: list[Task] = []
        self._loaded_excel_path: Path | None = None
        # 配方文件（独立于委托 Excel）：拖入后识别，运行时交给【编辑配方】弹窗使用
        self._formula_path: Path | None = None
        self._formula_sheets: list[FormulaSheet] = []

        self.setWindowTitle("RPA脚本")
        self.resize(1080, 800)
        self.setMinimumSize(940, 640)
        # 整个窗口都接受拖放：用户不必精确瞄准接收区。
        self.setAcceptDrops(True)
        self._build_ui()
        # 默认直接用内置配置（原 jyxt_preset.json 写死在代码里），不再要求配置文件存在
        self.load_builtin_config()
        # 默认带上随包交付的委托数据；优先新版批量导入模板（一行一个产品）
        default_excel = self._root / "data" / "委托数据导入模板.xlsx"
        if not default_excel.is_file():
            default_excel = self._root / "data" / "药监委托单.xls"
        if default_excel.is_file():
            try:
                self.load_excel_tasks(default_excel)
            except Exception as exc:
                self.append_log(f"默认委托单读取失败：{exc}")

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        # Larger controls: this is a desktop operator tool, so generous click
        # targets matter more than squeezing every pixel.
        self.setStyleSheet(
            """
            QPushButton {
                min-height: 38px;
                padding: 0 14px;
                font-size: 14px;
            }
            QComboBox {
                min-height: 32px;
                font-size: 14px;
            }
            QGroupBox {
                font-weight: 600;
            }
            QPushButton#stopButton:enabled {
                color: #b42318;
                font-weight: 600;
            }
            """
        )
        root_layout = QVBoxLayout(central)
        root_layout.setSpacing(10)

        data_box = QGroupBox("数据与运行")
        data_layout = QVBoxLayout(data_box)
        # Excel 入口：拖拽优先，点击区域仍可回退到文件对话框。
        self.drop_zone = ExcelDropZone()
        self.drop_zone.clicked.connect(self.browse_excel)
        self.drop_zone.dropped.connect(self.on_excel_dropped)
        self.drop_zone.notice.connect(self.append_log)
        data_layout.addWidget(self.drop_zone)

        # 配方表入口：独立拖拽区，专门识别配方文件（.xls/.xlsx/.xlsm），
        # 填写申请表时按识别结果自动往【编辑配方】弹窗添加配方和原料明细。
        self.formula_zone = FormulaDropZone()
        self.formula_zone.clicked.connect(self.browse_formula)
        self.formula_zone.dropped.connect(self.on_formula_dropped)
        self.formula_zone.notice.connect(self.append_log)
        data_layout.addWidget(self.formula_zone)

        data_layout.addWidget(QLabel("选择要执行的产品（勾选后才会运行）："))
        self.task_list = QListWidget()
        self.task_list.setMaximumHeight(150)
        self.task_list.setAcceptDrops(False)
        self.task_list.itemChanged.connect(self.update_selected_count)
        data_layout.addWidget(self.task_list)

        select_row = QHBoxLayout()
        self.select_all_button = QPushButton("全选")
        self.select_all_button.clicked.connect(self.select_all_tasks)
        self.select_none_button = QPushButton("全不选")
        self.select_none_button.clicked.connect(self.select_no_tasks)
        self.reload_excel_button = QPushButton("重新读取Excel")
        self.reload_excel_button.clicked.connect(self.reload_excel_tasks)
        self.selected_count_label = QLabel("已勾选：0 个任务")
        select_row.addWidget(self.select_all_button)
        select_row.addWidget(self.select_none_button)
        select_row.addWidget(self.reload_excel_button)
        select_row.addWidget(self.selected_count_label)
        data_layout.addLayout(select_row)

        action_row = QHBoxLayout()
        self.run_button = QPushButton("运行完整流程")
        self.run_button.clicked.connect(lambda: self.start_run("run"))
        self.step_button = QPushButton("分步运行")
        self.step_button.setToolTip(
            "分步执行：首次点击执行第 1 步，之后按钮变为“下一步”，每点一次只执行一个步骤"
        )
        self.step_button.clicked.connect(lambda: self.start_run("step"))
        self.stop_button = QPushButton("停止")
        self.stop_button.setObjectName("stopButton")
        self.stop_button.setToolTip("立即停止当前流程（运行中/分步中均可随时中断）")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_run)
        self.output_button = QPushButton("结果目录")
        self.output_button.clicked.connect(lambda: self._open_dir(self._output_dir))
        for button in (
            self.run_button,
            self.step_button,
            self.stop_button,
            self.output_button,
        ):
            action_row.addWidget(button)
        data_layout.addLayout(action_row)
        root_layout.addWidget(data_box)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        root_layout.addWidget(self.progress)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        # 日志区不拦截文件拖放，让拖拽落到窗口任意位置都能被识别。
        self.log_view.setAcceptDrops(False)
        root_layout.addWidget(QLabel("运行日志："))
        root_layout.addWidget(self.log_view)

        warning = QLabel(
            ""
        )
        warning.setWordWrap(True)
        root_layout.addWidget(warning)

        self.statusBar().showMessage("就绪")
        self.connection_label = QLabel("浏览器连接：未连接")
        self.connection_label.setStyleSheet("color: #666666; padding: 0 8px;")
        self.statusBar().addPermanentWidget(self.connection_label)

    def append_log(self, message: str) -> None:
        self.log_view.append(message)

    # ------------------------------------------------------------------
    # Background runner plumbing
    # ------------------------------------------------------------------
    def poll_runner(self) -> None:
        """Drain events emitted by the Playwright runner thread."""
        if self._poll_pending:
            return
        try:
            events = self._runner.poll()
        except Exception:
            return
        just_finished = False
        for event in events:
            kind = event[0] if event else None
            if kind == "log":
                self.append_log(str(event[1]))
            elif kind == "progress":
                _, current, total, name = event[:4]
                try:
                    current = int(current)
                    total = int(total)
                except (TypeError, ValueError):
                    current, total = 0, 100
                if total and total > 0:
                    self.progress.setRange(0, total)
                    self.progress.setValue(min(max(current, 0), total))
                self.statusBar().showMessage(str(name))
            elif kind == "health":
                payload = event[1] if len(event) > 1 else {}
                try:
                    self._health_pending = False
                    if isinstance(payload, dict):
                        connected = bool(payload.get("connected", False))
                        generation = int(payload.get("generation", 0) or 0)
                    else:
                        connected, generation = False, 0
                except (TypeError, ValueError):
                    connected, generation = False, 0
                self.connection_label.setText(
                    f"浏览器连接：{'已连接' if connected else '未连接'}"
                    f"（会话 #{generation}）"
                )
                if not connected:
                    self.statusBar().showMessage("浏览器连接已断开")
            elif kind in ("step_state", "step_ready"):
                payload = event[1] if len(event) > 1 else {}
                self._apply_step_state(payload)
            elif kind == "finished":
                payload = event[1] if len(event) > 1 else {}
                self._running = False
                self._step_active = False
                self._stopping = False
                self._set_step_button(False)
                self._update_stop_button()
                just_finished = True
                if isinstance(payload, dict) and payload.get("stopped"):
                    self.append_log("流程已停止")
                    self.progress.setValue(0)
                    self.statusBar().showMessage("已停止")
                else:
                    self._handle_finished(payload)
            elif kind == "error":
                message = str(event[1]) if len(event) > 1 else "未知错误"
                self._health_errors.append(message)
                self.append_log(f"错误：{message}")
                QMessageBox.critical(self, "运行错误", message)
                self._running = False
                self._step_active = False
                self._stopping = False
                self._set_step_button(False)
                self._update_stop_button()
                just_finished = True
        if not self._running and not self._step_active and not just_finished:
            self.progress.setValue(0)
            self.statusBar().showMessage("就绪")

    def _update_stop_button(self) -> None:
        """仅在有任务运行或分步会话进行中时允许点击“停止”。"""
        self.stop_button.setEnabled(
            bool((self._running or self._step_active) and not self._stopping)
        )

    def stop_run(self) -> None:
        """停止按钮：立刻中断当前完整流程 / 分步流程（含等待人工登录阶段）。"""
        if not (self._running or self._step_active) or self._stopping:
            return
        self._stopping = True
        self.stop_button.setEnabled(False)
        self.append_log("已请求停止，正在中断当前流程…")
        self.statusBar().showMessage("正在停止…")
        try:
            self._runner.request_stop(None, self._output_dir)
        except Exception as exc:
            self._stopping = False
            self._update_stop_button()
            self.append_log(f"停止请求提交失败：{exc}")

    def _apply_step_state(self, payload: Any) -> None:
        """Sync step button, active flag and progress bar from a step event."""
        if not isinstance(payload, dict):
            return
        # step_ready 旧事件不带 active 字段；语义上「一步完成、等待下一步」即进行中。
        active = bool(payload.get("active", True))
        self._step_active = active
        self._set_step_button(active)
        self._update_stop_button()
        step = payload.get("step")
        total = payload.get("total")
        if isinstance(step, int) and isinstance(total, int) and total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(min(max(step, 0), total))

    def _set_step_button(self, active: bool) -> None:
        if active:
            self.step_button.setText("下一步")
            self.step_button.setToolTip(
                "分步执行中：当前任务已完成，点击“下一步”继续下一个步骤"
            )
        else:
            self.step_button.setText("分步运行")
            self.step_button.setToolTip(
                "分步执行：首次点击执行第 1 步，之后按钮变为“下一步”，每点一次只执行一个步骤"
            )

    def _handle_finished(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        if payload.get("precheck"):
            self.append_log("预检完成")
            QMessageBox.information(self, "预检完成", "站点预检通过")
            return
        if payload.get("reconnect"):
            reused = payload.get("reused", False)
            self.append_log(f"重新连接完成（复用={reused}）")
            return
        if payload.get("step_mode"):
            self.append_log("分步流程已结束，结果已写入 output/")
            QMessageBox.information(
                self,
                "分步流程结束",
                f"结果目录：{payload.get('run_dir') or 'output/'}",
            )
            return
        results = payload.get("results") or []
        run_dir = payload.get("run_dir") or ""
        self.progress.setValue(100)
        if results:
            ok = sum(1 for r in results if r.get("success"))
            self.append_log(f"完整流程结束：{ok}/{len(results)} 个任务成功")
            QMessageBox.information(
                self,
                "运行完成",
                f"成功 {ok}/{len(results)} 个任务\n结果目录：{run_dir}",
            )
        else:
            self.append_log("完整流程结束（无结果）")
        self.statusBar().showMessage(f"运行完成：{run_dir}")

    def request_health(self) -> None:
        """Fire a read-only health probe on the runner thread."""
        if self._health_pending:
            return
        self._health_pending = True
        self._health_timer.stop()
        try:
            self._runner.submit_health()
        except Exception as exc:
            self._health_pending = False
            self._health_timer.start(15000)
            self.append_log(f"健康_probe 提交失败：{exc}")
            return
        # The runner answers on the same poll cycle we already drain.
        QTimer.singleShot(250, self._check_health_reply)

    def _check_health_reply(self) -> None:
        self._health_timer.start(15000)

    def start_run(self, mode: str) -> None:
        if self._stopping:
            QMessageBox.information(self, "提示", "正在停止上一个流程，请稍候再运行")
            return
        if mode in {"precheck", "reconnect"}:
            target_site = self._site
            if target_site is None:
                QMessageBox.warning(self, "提示", "请先加载站点配置")
                return
            self._running = True
            self._update_stop_button()
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.statusBar().showMessage(f"正在执行：{mode}")
            self._runner.submit(
                mode,
                target_site,
                None,
                None,
                self._output_dir,
            )
            return

        if mode == "step":
            tasks = self.selected_tasks()
            if not tasks:
                QMessageBox.warning(self, "提示", "请先在 Excel 列表里勾选至少一个任务")
                return
            target_site = self._site
            if target_site is None:
                QMessageBox.warning(self, "提示", "请先加载站点配置")
                return
            self._apply_formula_to_tasks(tasks)
            if not self._step_active:
                self._step_active = True
                self._update_stop_button()
                # 立即把按钮切成「下一步」，不必等后台第一步事件回传
                self._set_step_button(True)
                if not self._formula_sheets:
                    self.append_log("提示：尚未拖入配方文件，填写申请表时会跳过【编辑配方】")
                self._runner.submit(
                    "step_start",
                    target_site,
                    tasks,
                    None,
                    self._output_dir,
                )
            else:
                self._runner.submit(
                    "step_next",
                    target_site,
                    tasks,
                    None,
                    self._output_dir,
                )
            return

        if mode == "run":
            tasks = self.selected_tasks()
            if not tasks:
                QMessageBox.warning(self, "提示", "请先在 Excel 列表里勾选至少一个任务")
                return
            target_site = self._site
            if target_site is None:
                QMessageBox.warning(self, "提示", "请先加载站点配置")
                return
            if self._running or self._step_active:
                QMessageBox.information(self, "提示", "当前有正在运行的任务，请等它结束")
                return
            self._apply_formula_to_tasks(tasks)
            if not self._formula_sheets:
                self.append_log("提示：尚未拖入配方文件，填写申请表时会跳过【编辑配方】")
            self._running = True
            self._update_stop_button()
            self.progress.setRange(0, len(tasks) * _STEPS_PER_TASK)
            self.progress.setValue(0)
            self.statusBar().showMessage(f"正在运行：{len(tasks)} 个任务")
            self._runner.submit(
                "run",
                target_site,
                tasks,
                None,
                self._output_dir,
            )

    def closeEvent(self, event: QCloseEvent) -> None:
        self._poll_timer.stop()
        self._health_timer.stop()
        try:
            self._runner.submit("health", None, None, None, self._output_dir)
        except Exception:
            pass
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Misc
    # ------------------------------------------------------------------
    def _open_dir(self, path: Path) -> None:
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except AttributeError:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def load_builtin_config(self) -> None:
        """加载写死在代码里的默认站点配置（原 jyxt_preset.json），无需配置文件。"""
        self._site = SiteConfig.builtin_default()
        self.append_log(f"已加载内置站点配置：{self._site.name}")

    # ------------------------------------------------------------------
    # Excel 接入：拖拽优先，点击接收区仍可回退到文件对话框
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        # 窗口任意位置的拖拽都交给接收区统一处理（含视觉高亮）。
        self.drop_zone.dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        self.drop_zone.dragMoveEvent(event)

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self.drop_zone.dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.drop_zone.dropEvent(event)

    def _excel_change_blocked(self) -> bool:
        if self._running or self._step_active or self._stopping:
            QMessageBox.information(self, "提示", "当前有任务正在运行，请等它结束后再更换 Excel")
            self.drop_zone.revert()
            return True
        return False

    def browse_excel(self) -> None:
        if self._excel_change_blocked():
            return
        start_dir = self._loaded_excel_path.parent if self._loaded_excel_path else self._root / "data"
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 Excel 数据文件",
            str(start_dir if start_dir.is_dir() else self._root / "data"),
            "Excel 文件 (*.xlsx *.xlsm *.xls)",
        )
        if path:
            self.append_log(f"已选择 Excel：{path}")
            self.load_excel_tasks(Path(path))

    def on_excel_dropped(self, path: Path) -> None:
        if self._excel_change_blocked():
            return
        self.append_log(f"已拖入 Excel：{path}")
        self.load_excel_tasks(Path(path))

    def reload_excel_tasks(self) -> None:
        path = self._loaded_excel_path
        if path is None or not path.is_file():
            QMessageBox.warning(self, "提示", "请先把 Excel 文件拖到接收区")
            return
        self.load_excel_tasks(path)

    def load_excel_tasks(self, path: Path) -> None:
        json_path: Path | None = None
        batch_json_count = 0
        try:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            json_dir = self._output_dir / "order_json"
            # 批量导入模板：每一行产品先落一份标准 JSON，行数 = 任务数。
            if is_batch_import_workbook(path):
                json_dir.mkdir(parents=True, exist_ok=True)
                for row_json in excel_to_batch_order_json(path):
                    accept_no = str(row_json.get("accept_no") or f"row{row_json.get('row_number', 0):03d}")
                    row_path = json_dir / f"{stamp}_{accept_no}.json"
                    row_path.write_text(
                        json.dumps(row_json, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    batch_json_count += 1
            # 真实单张委托单先落一份标准 JSON，后续字段映射和排查都以 JSON 为准。
            elif is_order_workbook(path):
                order_json = excel_to_order_json(path)
                json_dir.mkdir(parents=True, exist_ok=True)
                accept_no = str(order_json.get("accept_no") or "order")
                json_path = json_dir / f"{stamp}_{accept_no}.json"
                json_path.write_text(
                    json.dumps(order_json, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            tasks = load_tasks(path)
        except FormulaTableError:
            # 拖入/选到的是配方表：自动转交「配方文件」区识别，不再当作委托数据报错
            self.drop_zone.revert()
            self.append_log(f"识别为配方表，已转交配方文件区：{path.name}")
            self.load_formula_file(path)
            return
        except ExcelFormatError as exc:
            # 文件能打开但不是委托数据或结构不完整：给出明确中文提示，
            # 保留当前已加载的任务与接收区显示不变。
            self.drop_zone.revert()
            self.append_log(f"无法使用该 Excel：{exc}")
            QMessageBox.warning(self, "Excel 无法使用", str(exc))
            return
        except Exception as exc:
            self.drop_zone.revert()
            self.append_log(f"读取 Excel 失败：{exc}")
            QMessageBox.critical(self, "读取 Excel 失败", f"读取《{path.name}》失败：{exc}")
            return
        self.drop_zone.set_loaded(path)

        if batch_json_count:
            self.append_log(
                f"批量委托模板已逐行转换为 JSON：{batch_json_count} 行（{json_dir}）"
            )
        if json_path is not None:
            self.append_log(f"委托单已转换为 JSON：{json_path}")
        self._tasks = tasks
        self._loaded_excel_path = path
        self.task_list.clear()
        for index, task in enumerate(tasks, start=1):
            item = QListWidgetItem(f"{index}. {task.bill.product_name}  [{task.task_id}]")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.task_list.addItem(item)
        self.update_selected_count()
        self.append_log(f"Excel 读取完成，共 {len(tasks)} 个任务，默认全部勾选")

    # ------------------------------------------------------------------
    # 配方表接入：独立拖拽区，专门识别配方文件（.xls/.xlsx/.xlsm）
    # ------------------------------------------------------------------
    def _formula_change_blocked(self) -> bool:
        if self._running or self._step_active or self._stopping:
            QMessageBox.information(self, "提示", "当前有任务正在运行，请等它结束后再更换配方文件")
            self.formula_zone.revert()
            return True
        return False

    def browse_formula(self) -> None:
        if self._formula_change_blocked():
            return
        start_dir = self._formula_path.parent if self._formula_path else self._root / "data"
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择配方表文件",
            str(start_dir if start_dir.is_dir() else self._root / "data"),
            "Excel 配方表 (*.xls *.xlsx *.xlsm)",
        )
        if path:
            self.append_log(f"已选择配方表：{path}")
            self.load_formula_file(Path(path))

    def on_formula_dropped(self, path: Path) -> None:
        if self._formula_change_blocked():
            return
        self.append_log(f"已拖入配方表：{path}")
        self.load_formula_file(Path(path))

    def load_formula_file(self, path: Path) -> None:
        """解析配方表（一个 sheet = 一个配方），成功后供【编辑配方】弹窗填写使用。"""
        try:
            sheets = parse_formula_sheets(path)
        except FormulaFormatError as exc:
            # 不是配方表 / 内容缺少必填列：保留上一次已识别的配方，只提示原因
            self.formula_zone.revert()
            self.append_log(f"无法识别配方表：{exc}")
            QMessageBox.warning(self, "配方表无法使用", str(exc))
            return
        except Exception as exc:
            self.formula_zone.revert()
            self.append_log(f"读取配方表失败：{exc}")
            QMessageBox.critical(self, "读取配方表失败", f"读取《{path.name}》失败：{exc}")
            return

        json_path: Path | None = None
        try:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            formula_dir = self._output_dir / "formula_json"
            formula_dir.mkdir(parents=True, exist_ok=True)
            json_path = formula_dir / f"{stamp}_{path.stem}.json"
            json_path.write_text(
                json.dumps([asdict(sheet) for sheet in sheets], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            json_path = None
            self.append_log(f"配方 JSON 保存失败（不影响使用）：{exc}")

        self._formula_path = path
        self._formula_sheets = sheets
        self.formula_zone.set_loaded_formula(path, sheets)
        total_rows = sum(len(sheet.rows) for sheet in sheets)
        self.append_log(f"配方表识别完成：{path.name}，共 {len(sheets)} 个配方、{total_rows} 种原料")
        for index, sheet in enumerate(sheets, start=1):
            self.append_log(f"  配方{index}：{sheet.name}（{len(sheet.rows)} 种原料）")
        if json_path is not None:
            self.append_log(f"配方 JSON：{json_path}")

    def _apply_formula_to_tasks(self, tasks: list[Task]) -> None:
        """把当前识别的配方表挂到本次要运行的每个任务上（供 step_fill 使用）。"""
        sheets = list(self._formula_sheets)
        for task in tasks:
            task.bill.formula_sheets = list(sheets)

    def update_selected_count(self) -> None:
        self.selected_count_label.setText(
            f"已勾选：{len(self.selected_tasks())} / {self.task_list.count()} 个任务"
        )

    def select_all_tasks(self) -> None:
        for index in range(self.task_list.count()):
            self.task_list.item(index).setCheckState(Qt.CheckState.Checked)
        self.update_selected_count()

    def select_no_tasks(self) -> None:
        for index in range(self.task_list.count()):
            self.task_list.item(index).setCheckState(Qt.CheckState.Unchecked)
        self.update_selected_count()

    def selected_tasks(self) -> list[Task]:
        result: list[Task] = []
        for index, task in enumerate(self._tasks):
            if index >= self.task_list.count():
                break
            item = self.task_list.item(index)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                result.append(task)
        return result

    def _preferred_port(self) -> int | None:
        """Port taken from the current start URL, so the site matches it."""
        raw = self._site.start_url.strip() if self._site is not None else ""
        if not raw:
            return None
        try:
            return urlparse(raw if "://" in raw else "http://" + raw).port
        except ValueError:
            return None


def main() -> int:
    app = QApplication(sys.argv)
    # PyInstaller onefile 会解压到 _MEIxxxxx 临时目录，__file__ 不能当项目根目录；
    # 必须用 exe 所在目录（dist/）才能读到随包交付的 config/ 与 data/。
    window = MainWindow(project_root())
    window.show()
    return app.exec()

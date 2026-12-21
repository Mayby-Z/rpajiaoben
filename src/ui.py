"""PyQt6 GUI for the integrated configurable order tool."""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QCloseEvent, QDesktopServices
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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
from .excel_loader import load_tasks
from .models import Task
from .order_parser import excel_to_order_json, is_order_workbook
from .runner import AutomationRunner

# Preset order shown in the UI and the JSON file each option loads.
_PRESET_FILES = (
    ("化妆品注册和备案检验信息管理系统", "jyxt_preset.json"),
    ("自定义授权配置", "custom_template.json"),
)

# Mirror runner._STEPS_PER_TASK so the progress bar stays in sync.
_STEPS_PER_TASK = 11


@dataclass
class _Health:
    connected: bool = False
    generation: int = 0


class MainWindow(QMainWindow):
    def __init__(self, project_root: Path) -> None:
        super().__init__()
        self._root = project_root
        self._config_dir = project_root / "config"
        self._screenshot_dir = project_root / "screenshots"
        self._output_dir = project_root / "output"

        self._running = False
        self._step_active = False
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

        self.setWindowTitle("RPA脚本")
        self.resize(1080, 800)
        self.setMinimumSize(940, 640)
        self._build_ui()
        self.load_config(self._config_dir / "jyxt_preset.json")
        # 默认带上随包交付的委托单，打开即可直接点「运行完整流程」
        default_excel = self._root / "data" / "药监委托单.xls"
        if default_excel.is_file():
            self.excel_path.setText(str(default_excel))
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
            QLineEdit, QComboBox {
                min-height: 32px;
                font-size: 14px;
            }
            QGroupBox {
                font-weight: 600;
            }
            """
        )
        root_layout = QVBoxLayout(central)
        root_layout.setSpacing(10)

        site_box = QGroupBox("站点配置（可替换）")
        site_layout = QVBoxLayout(site_box)

        preset_row = QHBoxLayout()
        self.preset_combo = QComboBox()
        self.preset_combo.addItems([label for label, _ in _PRESET_FILES])
        self.preset_combo.setMinimumWidth(320)
        self.preset_combo.currentIndexChanged.connect(self.on_preset_changed)
        preset_row.addWidget(QLabel("预设："))
        preset_row.addWidget(self.preset_combo)

        self.config_path = QLineEdit()
        self.config_browse = QPushButton("浏览配置")
        self.config_browse.clicked.connect(self.browse_config)
        preset_row.addWidget(self.config_path)
        preset_row.addWidget(self.config_browse)

        self.load_config_button = QPushButton("加载配置")
        self.load_config_button.clicked.connect(self.load_selected_config)
        preset_row.addWidget(self.load_config_button)

        self.save_config_button = QPushButton("保存配置")
        self.save_config_button.clicked.connect(self.save_config)
        preset_row.addWidget(self.save_config_button)

        self.open_config_button = QPushButton("编辑JSON")
        self.open_config_button.clicked.connect(self.open_config_file)
        preset_row.addWidget(self.open_config_button)
        site_layout.addLayout(preset_row)

        fields = QFormLayout()
        self.name_edit = QLineEdit()
        self.start_url_edit = QLineEdit()
        self.host_edit = QLineEdit()
        fields.addRow("站点名称", self.name_edit)
        fields.addRow("起始URL", self.start_url_edit)
        fields.addRow("预期主机名", self.host_edit)
        site_layout.addLayout(fields)
        root_layout.addWidget(site_box)

        data_box = QGroupBox("数据与运行")
        data_layout = QVBoxLayout(data_box)
        excel_row = QHBoxLayout()
        self.excel_path = QLineEdit()
        self.excel_browse = QPushButton("选择Excel")
        self.excel_browse.clicked.connect(self.browse_excel)
        excel_row.addWidget(self.excel_path)
        excel_row.addWidget(self.excel_browse)
        data_layout.addLayout(excel_row)

        data_layout.addWidget(QLabel("选择要执行的产品（勾选后才会运行）："))
        self.task_list = QListWidget()
        self.task_list.setMaximumHeight(150)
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
        self.precheck_button = QPushButton("预检当前配置")
        self.precheck_button.clicked.connect(lambda: self.start_run("precheck"))
        self.reconnect_button = QPushButton("重新连接浏览器")
        self.reconnect_button.clicked.connect(lambda: self.start_run("reconnect"))
        self.run_button = QPushButton("运行完整流程")
        self.run_button.clicked.connect(lambda: self.start_run("run"))
        self.step_button = QPushButton("分步运行")
        self.step_button.setToolTip(
            "分步执行：首次点击执行第 1 步，之后按钮变为“下一步”，每点一次只执行一个步骤"
        )
        self.step_button.clicked.connect(lambda: self.start_run("step"))
        self.shot_button = QPushButton("截图目录")
        self.shot_button.clicked.connect(lambda: self._open_dir(self._screenshot_dir))
        self.output_button = QPushButton("结果目录")
        self.output_button.clicked.connect(lambda: self._open_dir(self._output_dir))
        for button in (
            self.precheck_button,
            self.reconnect_button,
            self.run_button,
            self.step_button,
            self.shot_button,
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
        root_layout.addWidget(QLabel("运行日志："))
        root_layout.addWidget(self.log_view)

        warning = QLabel(
            "默认只连已授权的测试系统。自定义站点必须是你有授权的非生产测试系统；本程序不登录、不识别验证码。"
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
                self._set_step_button(False)
                self._handle_finished(payload)
            elif kind == "error":
                message = str(event[1]) if len(event) > 1 else "未知错误"
                self._health_errors.append(message)
                self.append_log(f"错误：{message}")
                QMessageBox.critical(self, "运行错误", message)
                self._running = False
                self._step_active = False
                self._set_step_button(False)
        if not self._running and not self._step_active:
            self.progress.setValue(0)
            self.statusBar().showMessage("就绪")

    def _apply_step_state(self, payload: Any) -> None:
        """Sync step button, active flag and progress bar from a step event."""
        if not isinstance(payload, dict):
            return
        # step_ready 旧事件不带 active 字段；语义上「一步完成、等待下一步」即进行中。
        active = bool(payload.get("active", True))
        self._step_active = active
        self._set_step_button(active)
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
        if mode in {"precheck", "reconnect"}:
            target_site = self._site
            if target_site is None:
                QMessageBox.warning(self, "提示", "请先加载站点配置")
                return
            self._running = True
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.statusBar().showMessage(f"正在执行：{mode}")
            self._runner.submit(
                mode,
                target_site,
                None,
                self._screenshot_dir,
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
            if not self._step_active:
                self._step_active = True
                # 立即把按钮切成「下一步」，不必等后台第一步事件回传
                self._set_step_button(True)
                self._runner.submit(
                    "step_start",
                    target_site,
                    tasks,
                    self._screenshot_dir,
                    self._output_dir,
                )
            else:
                self._runner.submit(
                    "step_next",
                    target_site,
                    tasks,
                    self._screenshot_dir,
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
            self._running = True
            self.progress.setRange(0, len(tasks) * _STEPS_PER_TASK)
            self.progress.setValue(0)
            self.statusBar().showMessage(f"正在运行：{len(tasks)} 个任务")
            self._runner.submit(
                "run",
                target_site,
                tasks,
                self._screenshot_dir,
                self._output_dir,
            )

    def closeEvent(self, event: QCloseEvent) -> None:
        self._poll_timer.stop()
        self._health_timer.stop()
        try:
            self._runner.submit("health", None, None, self._screenshot_dir, self._output_dir)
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

    def on_preset_changed(self, index: int) -> None:
        if 0 <= index < len(_PRESET_FILES):
            _, filename = _PRESET_FILES[index]
            self.config_path.setText(str(self._config_dir / filename))
            self.load_selected_config()

    def browse_config(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择站点配置",
            str(self._config_dir),
            "JSON 文件 (*.json)",
        )
        if path:
            self.config_path.setText(path)
            self.load_selected_config()

    def load_selected_config(self) -> None:
        raw = self.config_path.text().strip()
        if not raw:
            return
        self.load_config(Path(raw))

    def load_config(self, path: Path) -> None:
        if not path.is_file():
            self.append_log(f"配置文件不存在：{path}")
            return
        try:
            self._site = SiteConfig.load(path)
        except Exception as exc:
            QMessageBox.critical(self, "错误", f"加载配置失败：{exc}")
            return
        self.config_path.setText(str(path))
        self.name_edit.setText(self._site.name)
        self.start_url_edit.setText(self._site.start_url)
        self.host_edit.setText(self._site.expected_host)
        self.append_log(f"已加载站点配置：{self._site.name}")
        configured = sum(1 for value in self._site.selectors.values() if str(value).strip())
        if configured == 0:
            self.append_log(
                "配置提醒：当前站点未配置任何页面元素选择器（selectors 为空），"
                "运行时只会打开/识别页面，不会点击或填写网页元素。"
            )

    def save_config(self) -> None:
        if self._site is None:
            QMessageBox.warning(self, "提示", "请先加载配置")
            return
        self._site.name = self.name_edit.text().strip()
        self._site.start_url = self.start_url_edit.text().strip()
        self._site.expected_host = self.host_edit.text().strip()
        raw = self.config_path.text().strip()
        if not raw:
            QMessageBox.warning(self, "提示", "请先指定配置文件路径")
            return
        try:
            self._site.save(raw)
        except Exception as exc:
            QMessageBox.critical(self, "错误", f"保存配置失败：{exc}")
            return
        self.append_log(f"配置已保存：{raw}")

    def open_config_file(self) -> None:
        raw = self.config_path.text().strip()
        if not raw:
            QMessageBox.warning(self, "提示", "请先指定配置文件路径")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(raw).resolve())))

    def browse_excel(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 Excel 数据文件",
            str(self._root / "data"),
            "Excel 文件 (*.xlsx *.xlsm *.xls)",
        )
        if path:
            self.excel_path.setText(path)
            self.append_log(f"已选择 Excel：{path}")
            self.load_excel_tasks(Path(path))

    def reload_excel_tasks(self) -> None:
        raw = self.excel_path.text().strip()
        path = Path(raw) if raw else None
        if path is None or not path.is_file():
            QMessageBox.warning(self, "提示", "请先选择有效的 Excel 文件")
            return
        self.load_excel_tasks(path)

    def load_excel_tasks(self, path: Path) -> None:
        json_path: Path | None = None
        try:
            # 真实委托单先落一份标准 JSON，后续字段映射和排查都以 JSON 为准。
            if is_order_workbook(path):
                order_json = excel_to_order_json(path)
                json_dir = self._output_dir / "order_json"
                json_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                accept_no = str(order_json.get("accept_no") or "order")
                json_path = json_dir / f"{stamp}_{accept_no}.json"
                json_path.write_text(
                    json.dumps(order_json, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            tasks = load_tasks(path)
        except Exception as exc:
            QMessageBox.critical(self, "错误", f"读取 Excel 失败：{exc}")
            return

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
        raw = self.start_url_edit.text().strip()
        if not raw and self._site is not None:
            raw = self._site.start_url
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

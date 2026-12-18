"""PyQt6 GUI for the integrated configurable order tool."""

from __future__ import annotations

import json
import sys
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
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

from .config import SiteConfig
from .excel_loader import load_tasks
from .models import Task
from .order_parser import excel_to_order_json, is_order_workbook
from .runner import AutomationRunner
from .server import start_local_server

# Preset order shown in the UI and the JSON file each option loads.
_PRESET_FILES = (
    ("本地演示配置", "local_demo.json"),
    ("化妆品注册和备案检验信息管理系统", "jyxt_preset.json"),
    ("自定义授权配置", "custom_template.json"),
)


class MainWindow(QMainWindow):
    def __init__(self, project_root: Path) -> None:
        super().__init__()
        self._root = project_root
        self._webapp_dir = project_root / "webapp"
        self._config_dir = project_root / "config"
        self._screenshot_dir = project_root / "screenshots"
        self._output_dir = project_root / "output"

        self._server: ThreadingHTTPServer | None = None
        self._base_url: str | None = None
        self._running = False

        # Playwright lives on one dedicated Python thread for the whole app.
        self._runner = AutomationRunner()
        self._runner.start()
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self.poll_runner)
        self._poll_timer.start(100)
        self._health_pending = False
        self._health_timer = QTimer(self)
        self._health_timer.timeout.connect(self.request_health)
        self._health_timer.start(15000)
        self._site: SiteConfig | None = None
        self._tasks: list[Task] = []
        self._loaded_excel_path: Path | None = None
        self._step_active = False

        self.setWindowTitle("RPA脚本")
        self.resize(1080, 800)
        self.setMinimumSize(940, 640)
        self._build_ui()
        self.load_config(self._config_dir / "local_demo.json")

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
        self.start_site_button = QPushButton("启动本地演示站点")
        self.start_site_button.clicked.connect(self.start_site)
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
            self.start_site_button,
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
            "默认只连本地演示站点。自定义站点必须是你有授权的非生产测试系统；本程序不登录、不识别验证码。"
        )
        warning.setWordWrap(True)
        root_layout.addWidget(warning)

        self.statusBar().showMessage("就绪")
        self.connection_label = QLabel("浏览器连接：未连接")
        self.connection_label.setStyleSheet("color: #666666; padding: 0 8px;")
        self.statusBar().addPermanentWidget(self.connection_label)

    def append_log(self, message: str) -> None:
        self.log_view.append(message)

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

    def start_site(self) -> None:
        """Only start the local demo site; never touch the configured URLs."""
        if self._base_url is not None:
            QMessageBox.information(self, "提示", f"本地站点已运行：{self._base_url}")
            return
        try:
            self._server, _, self._base_url = start_local_server(
                self._webapp_dir, self._preferred_port()
            )
        except Exception as exc:
            QMessageBox.critical(self, "错误", f"启动本地站点失败：{exc}")
            return
        self.append_log(f"本地站点已启动：{self._base_url}（起始URL未改动）")

    def ensure_local_site(self) -> None:
        """Start the local demo site on demand so a run never hits a dead port."""
        if self._base_url is not None:
            return
        if self._site is None:
            return
        host = self._site.expected_host.strip().lower()
        if host not in {"127.0.0.1", "localhost"}:
            return
        preferred = self._preferred_port()
        try:
            self._server, _, self._base_url = start_local_server(self._webapp_dir, preferred)
        except Exception as exc:
            self.append_log(f"自动启动本地站点失败：{exc}")
            return
        self._site.base_url = self._base_url
        if preferred is not None and not self._base_url.endswith(f":{preferred}"):
            self._site.start_url = self._rebase_start_url(self._base_url)
            self.start_url_edit.setText(self._site.start_url)
            self.append_log(
                f"端口 {preferred} 已被占用，站点改用 {self._base_url}，起始URL已同步"
            )
        self.append_log(f"已自动启动本地站点：{self._base_url}")

    def _rebase_start_url(self, base_url: str) -> str:
        """Point the start URL at the port the local server actually bound."""
        if self._site is None:
            return ""
        raw = self.start_url_edit.text().strip() or self._site.start_url
        parsed = urlparse(raw)
        path = parsed.path or "/list.html"
        query = f"?{parsed.query}" if parsed.query else ""
        return f"{base_url}{path}{query}"

    def start_run(self, mode: str) -> None:
        if self._running:
            QMessageBox.information(self, "提示", "任务正在运行，请稍候")
            return
        if self._site is None:
            QMessageBox.warning(self, "提示", "请先加载站点配置")
            return
        self.ensure_local_site()
        self._site.name = self.name_edit.text().strip()
        self._site.start_url = self.start_url_edit.text().strip()
        self._site.expected_host = self.host_edit.text().strip()

        # "step" is one toggle button: first click starts step 1, later clicks
        # advance exactly one stage at a time.
        actual_mode = mode
        if mode == "step":
            actual_mode = "step_next" if self._step_active else "step_start"

        excel_raw = self.excel_path.text().strip()
        excel_path = Path(excel_raw) if excel_raw else None
        selected: list[Task] | None = None
        if actual_mode in {"run", "step_start"}:
            if excel_path is None or not excel_path.is_file():
                QMessageBox.warning(self, "提示", "请先选择有效的 Excel 文件")
                return
            if self._loaded_excel_path != excel_path or not self._tasks:
                self.load_excel_tasks(excel_path)
            selected = self.selected_tasks()
            if not selected:
                QMessageBox.warning(self, "提示", "请至少勾选一个产品")
                return

        if actual_mode not in {"step_next"}:
            self.log_view.clear()
            self.progress.setValue(0)
        if actual_mode == "run" and self._step_active:
            # Full run intentionally replaces any unfinished step session.
            self._step_active = False
            self.step_button.setText("分步运行")
        elif actual_mode in {"precheck", "reconnect"} and self._step_active:
            self._step_active = False
            self.step_button.setText("分步运行")

        self._running = True
        self.run_button.setEnabled(False)
        self.precheck_button.setEnabled(False)
        self.reconnect_button.setEnabled(False)
        self.step_button.setEnabled(False)
        if not self.connection_label.text().startswith("浏览器连接：已连接"):
            self.connection_label.setText("浏览器连接：正在连接 / 等待 Chrome 授权…")
            self.connection_label.setStyleSheet("color: #b54708; padding: 0 8px;")
        if actual_mode == "reconnect":
            self.statusBar().showMessage("正在检查浏览器连接…")
        elif actual_mode == "precheck":
            self.statusBar().showMessage("正在预检当前配置…")
        elif actual_mode == "run":
            self.statusBar().showMessage("正在执行流程…")
        elif actual_mode == "step_start":
            self.statusBar().showMessage("正在开始分步执行…")
        else:
            self.statusBar().showMessage("正在执行下一步…")

        self._runner.submit(
            actual_mode,
            self._site,
            selected,
            self._screenshot_dir,
            self._output_dir,
        )

    def request_health(self) -> None:
        """Ask the Playwright thread for a read-only connection health probe."""
        if self._running or self._health_pending or self._site is None:
            return
        self._health_pending = True
        self._runner.submit_health()

    def update_connection_status(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        connected = bool(payload.get("connected"))
        generation = int(payload.get("generation") or 0)
        if connected:
            text = f"浏览器连接：已连接（会话 #{generation}）" if generation else "浏览器连接：已连接"
            color = "#1a7f37"
        elif generation:
            text = "浏览器连接：已断开（下次运行会自动重连）"
            color = "#b54708"
        else:
            text = "浏览器连接：未连接"
            color = "#666666"
        self.connection_label.setText(text)
        self.connection_label.setStyleSheet(f"color: {color}; padding: 0 8px;")

    def poll_runner(self) -> None:
        for event in self._runner.poll():
            kind = event[0]
            if kind == "log":
                self.append_log(str(event[1]))
            elif kind == "progress":
                self.on_progress(int(event[1]), int(event[2]), str(event[3]))
            elif kind == "health":
                self._health_pending = False
                self.update_connection_status(event[1])
            elif kind == "step_state":
                self.on_step_state(event[1])
            elif kind == "step_ready":
                self.on_step_ready(event[1])
            elif kind == "finished":
                self.on_finished(event[1])
            elif kind == "error":
                self.on_error(str(event[1]))

    def on_progress(self, current: int, total: int, name: str) -> None:
        self.progress.setRange(0, total)
        self.progress.setValue(current)
        self.statusBar().showMessage(f"{current}/{total}：{name}")

    def _set_step_active(self, active: bool) -> None:
        self._step_active = bool(active)
        self.step_button.setText("下一步" if self._step_active else "分步运行")

    def on_step_state(self, payload: object) -> None:
        if isinstance(payload, dict):
            self._set_step_active(bool(payload.get("active")))

    def on_step_ready(self, payload: object) -> None:
        self._running = False
        self.run_button.setEnabled(True)
        self.precheck_button.setEnabled(True)
        self.reconnect_button.setEnabled(True)
        self.step_button.setEnabled(True)
        if not isinstance(payload, dict):
            return
        self._set_step_active(bool(payload.get("active", True)))
        if payload.get("next_task"):
            message = (
                f"任务 {payload.get('task_index', 0)}/{payload.get('task_total', 0)} 已完成，"
                "点击“下一步”开始下一个任务"
            )
        else:
            message = (
                f"分步：第 {payload.get('step', 0)}/{payload.get('total', 0)} 步已完成"
                f"（{payload.get('name', '')}），点击“下一步”继续"
            )
        self.statusBar().showMessage(message)
        QTimer.singleShot(0, self.request_health)

    def on_finished(self, payload: object) -> None:
        self._running = False
        self.run_button.setEnabled(True)
        self.precheck_button.setEnabled(True)
        self.reconnect_button.setEnabled(True)
        self.step_button.setEnabled(True)
        self._set_step_active(False)
        QTimer.singleShot(0, self.request_health)
        if isinstance(payload, dict) and payload.get("reconnect"):
            if payload.get("reused"):
                self.append_log("当前浏览器连接正常，已复用现有会话（无需重新授权）")
                self.statusBar().showMessage("浏览器连接正常")
            else:
                self.append_log("浏览器连接已重新建立，现在可以点击“运行完整流程”")
                self.statusBar().showMessage("浏览器已重新连接")
        elif isinstance(payload, dict) and "results" in payload:
            results = payload["results"]
            success = sum(1 for item in results if item.get("success"))
            run_dir = payload.get("run_dir", "")
            self.append_log(f"全部结束：成功 {success} / {len(results)}")
            self.append_log(f"本次输出目录：{run_dir}")
            self.statusBar().showMessage("流程结束")
            is_step_mode = bool(payload.get("step_mode"))
            QMessageBox.information(
                self,
                "分步执行完成" if is_step_mode else "完成",
                f"成功 {success} / {len(results)}\n本次输出：{run_dir}",
            )
        else:
            self.append_log("预检通过")
            self.statusBar().showMessage("预检通过")
            QMessageBox.information(self, "预检", "当前配置预检通过")

    def on_error(self, message: str) -> None:
        self._running = False
        self.run_button.setEnabled(True)
        self.precheck_button.setEnabled(True)
        self.reconnect_button.setEnabled(True)
        self.step_button.setEnabled(True)
        self._set_step_active(False)
        self.append_log(f"错误：{message}")
        self.statusBar().showMessage("失败")
        QMessageBox.critical(self, "错误", message)

    @staticmethod
    def _open_dir(path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._health_timer.stop()
        self._poll_timer.stop()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    if getattr(sys, "frozen", False):
        project_root = Path(sys.executable).resolve().parent
    else:
        project_root = Path(__file__).resolve().parent.parent
    window = MainWindow(project_root)
    window.show()
    return app.exec()

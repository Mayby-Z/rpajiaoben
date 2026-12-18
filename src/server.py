"""Serve the local mock website and generate a real .xlsx export."""

from __future__ import annotations

import json
import socket
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from openpyxl import Workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        parsed = urlparse(self.path)
        if parsed.path == "/export.xlsx":
            self._serve_export_xlsx(parse_qs(parsed.query))
            return
        super().do_GET()

    def _serve_export_xlsx(self, params: dict[str, list[str]]) -> None:
        try:
            raw = params.get("data", ["{}"])[0]
            data = json.loads(raw)
            if not isinstance(data, dict):
                data = {"data": str(data)}
        except Exception:
            data = {}

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "委托申请表"
        thin = Side(style="thin", color="7f8c8d")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        center = Alignment(horizontal="center", vertical="center", wrap_text=True)
        left = Alignment(horizontal="left", vertical="center", wrap_text=True)
        head_fill = PatternFill("solid", fgColor="EAF2FF")
        for column in "ABCDEFG":
            sheet.column_dimensions[column].width = 18

        def put(row: int, column: int, value: object, *, bold: bool = False, align=center):
            cell = sheet.cell(row=row, column=column, value=value)
            cell.border = border
            cell.alignment = align
            if bold:
                cell.font = Font(bold=True)
            return cell

        def merged(row: int, start: int, end: int, value: object, *, bold: bool = False, align=center):
            sheet.merge_cells(start_row=row, start_column=start, end_row=row, end_column=end)
            return put(row, start, value, bold=bold, align=align)

        merged(1, 1, 7, f"申请编号：{data.get('acceptNo') or 'DEMO-2026-NEW'}")
        merged(2, 1, 7, "化妆品注册和备案检验申请表（本地演示）", bold=True)
        sheet["A2"].font = Font(bold=True, size=15)
        merged(3, 1, 7, "本地演示导出文件，非真实申报材料；数据由所选 Excel 生成")

        def label_value(row: int, label: str, value: object, label_col: int = 1, value_start: int = 3):
            put(row, label_col, label, bold=True)
            put(row, label_col + 1, "", bold=True)
            merged(row, value_start, 7, value, align=left)

        def pair(row: int, label1: str, value1: object, label2: str, value2: object):
            put(row, 1, label1, bold=True)
            merged(row, 2, 4, value1, align=left)
            put(row, 5, label2, bold=True)
            merged(row, 6, 7, value2, align=left)

        put(4, 1, "样品名称", bold=True)
        put(4, 2, "中文", bold=True)
        merged(4, 3, 7, data.get("productName", ""), align=left)
        put(5, 1, "", bold=True)
        put(5, 2, "外文", bold=True)
        merged(5, 3, 7, "/", align=left)
        pair(6, "样品规格", data.get("spec", ""), "样品数量", data.get("sampleNum", ""))
        pair(7, "颜色和物态", data.get("colorState", ""), "产品类别", data.get("productType", ""))
        pair(8, "生产日期或批号", data.get("lotNo", ""), "保质期或限期使用日期", data.get("lifeTime", ""))
        label_value(9, "保存条件", data.get("storage", ""))
        label_value(10, "检验要求", data.get("testRequirement", ""))
        pair(11, "送检单位名称", data.get("sender", ""), "生产国", data.get("senderCountry", "中国"))
        pair(12, "送检单位地址", data.get("senderAddress", ""), "联系电话", data.get("senderPhone", ""))
        pair(13, "联系人", data.get("senderContact", ""), "送检者", data.get("submitter", ""))
        pair(14, "生产企业名称", data.get("producer", ""), "生产国", data.get("producerCountry", "中国"))
        pair(15, "生产企业地址", data.get("producerAddress", ""), "联系电话", data.get("producerPhone", ""))
        label_value(16, "检验机构名称", data.get("labName", ""))
        label_value(17, "备注", data.get("remark", ""))
        pair(18, "送检者(签字)", data.get("submitter", ""), "送检日期", data.get("applyDate", ""))
        merged(19, 1, 7, "以下由注册备案检验机构填写：经审核，送检单位提交的样品和有关资料与上述申报内容一致，予以接收。")
        pair(20, "接收者(签字)", "", "接收日期", "")
        merged(21, 1, 7, "注：1、本申请表一式二份。 2、本表为本地演示导出，不代表任何真实业务申报。")
        for row in range(1, 22):
            sheet.row_dimensions[row].height = 26
            for column in range(1, 8):
                cell = sheet.cell(row=row, column=column)
                if not isinstance(cell, MergedCell) and cell.value is None:
                    cell.value = ""
                if row in (1, 2, 3, 19, 21):
                    cell.fill = head_fill

        buffer = BytesIO()
        workbook.save(buffer)
        payload = buffer.getvalue()

        self.send_response(200)
        self.send_header(
            "Content-Type",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.send_header(
            "Content-Disposition",
            "attachment; filename=\"export.xlsx\"; filename*=UTF-8''" + quote("委托申请表.xlsx"),
        )
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def _free_port(start: int = 8765, preferred: int | None = None) -> int:
    ports = [preferred] if preferred else []
    ports.extend(range(start, start + 50))
    for port in ports:
        if port is None:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("找不到可用端口")


def start_local_server(
    webapp_dir: str | Path,
    preferred_port: int | None = None,
) -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    directory = Path(webapp_dir)
    if not directory.is_dir():
        raise FileNotFoundError(f"演示站点目录不存在: {directory}")

    port = _free_port(preferred=preferred_port)
    handler = partial(QuietHandler, directory=str(directory))
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{port}"

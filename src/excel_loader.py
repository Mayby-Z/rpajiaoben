"""Excel -> typed Bill loader.

The loader mirrors the field names used by the original project so the data
shape stays familiar, but it performs no network calls and no UI automation.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .models import (
    Attachment,
    Bill,
    FormulaItem,
    OemItem,
    Task,
    TestItem,
)
from .order_parser import (
    excel_to_order_json,
    is_order_workbook,
    order_json_to_bill,
)

REQUIRED_SHEETS = ("主表", "OEM_生产信息", "配方", "检验项目", "附件")


class ExcelFormatError(ValueError):
    """Raised when the workbook structure is not usable."""


def _header(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _read_rows(worksheet: Any) -> list[dict[str, str]]:
    all_rows = list(worksheet.iter_rows(values_only=True))
    if not all_rows:
        return []

    headers = [_header(cell) for cell in all_rows[0]]
    if not any(headers):
        raise ExcelFormatError(f"Sheet《{worksheet.title}》缺少表头")

    rows: list[dict[str, str]] = []
    for raw in all_rows[1:]:
        if not any(_value(cell) for cell in raw):
            continue
        rows.append(
            {
                headers[index]: _value(raw[index]) if index < len(raw) else ""
                for index in range(len(headers))
                if headers[index]
            }
        )
    return rows


def load_bills(path: str | Path) -> list[Bill]:
    """Load every product row from ``主表`` into a :class:`Bill`."""
    workbook_path = Path(path)
    if not workbook_path.is_file():
        raise ExcelFormatError(f"Excel 文件不存在: {workbook_path}")

    workbook = load_workbook(workbook_path, data_only=True)
    missing = [name for name in REQUIRED_SHEETS if name not in workbook.sheetnames]
    if missing:
        raise ExcelFormatError(f"Excel 缺少 Sheet: {', '.join(missing)}")

    main_rows = _read_rows(workbook["主表"])
    oem_rows = _read_rows(workbook["OEM_生产信息"])
    formula_rows = _read_rows(workbook["配方"])
    test_rows = _read_rows(workbook["检验项目"])
    attachment_rows = _read_rows(workbook["附件"])

    bills: list[Bill] = []
    for main in main_rows:
        product_name = _value(main.get("产品名称"))
        if not product_name:
            continue

        bill = Bill(
            product_name=product_name,
            product_used_method=_value(main.get("使用方法")),
            wt_product_category1=_value(main.get("产品类别1")),
            wt_product_category2=_value(main.get("产品类别2")),
            other_requirements=_value(main.get("备注")),
            wt_submitter=_value(main.get("送检人")),
            enterprise_name=_value(main.get("生产企业")),
            residence=_value(main.get("企业地址")),
        )

        for row in oem_rows:
            if _value(row.get("产品名称")) != product_name:
                continue
            bill.oem_items.append(
                OemItem(
                    sample_specifications=_value(row.get("规格")),
                    sample_num=_value(row.get("数量")),
                    color_and_state=_value(row.get("颜色物态")),
                    lot_no=_value(row.get("批号")),
                    life_time=_value(row.get("有效期")),
                    storage=_value(row.get("保存条件")),
                    enterprise_name=_value(row.get("生产企业")),
                    address=_value(row.get("地址")),
                    laboratories=_value(row.get("检验机构")),
                )
            )

        for row in formula_rows:
            if _value(row.get("产品名称")) != product_name:
                continue
            bill.formula_items.append(
                FormulaItem(
                    formula_name=_value(row.get("配方名")),
                    composition_name=_value(row.get("标准中文名称")),
                    composition_inci=_value(row.get("INCI名称")),
                    raw_per=_value(row.get("原料含量")),
                    compounding_per=_value(row.get("原料中成份含量")),
                    actual_per=_value(row.get("实际成份含量")),
                    purpose=_value(row.get("使用目的")),
                    memo=_value(row.get("备注")),
                )
            )

        for row in test_rows:
            if _value(row.get("产品名称")) != product_name:
                continue
            bill.test_items.append(
                TestItem(
                    test_item=_value(row.get("检验项目")),
                    ftkc=_value(row.get("FTKC")) or "1",
                )
            )

        for row in attachment_rows:
            if _value(row.get("产品名称")) != product_name:
                continue
            bill.attachments.append(
                Attachment(
                    product_name=product_name,
                    kind=_value(row.get("类型")),
                    path=_value(row.get("本地路径")),
                )
            )

        bills.append(bill)

    if not bills:
        raise ExcelFormatError("《主表》中没有有效的产品数据")
    return bills


def load_order_tasks(path: str | Path, act: str = "委托单") -> list[Task]:
    """Convert one laboratory order workbook through canonical JSON."""
    data = excel_to_order_json(path)
    bill = order_json_to_bill(data)
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    task_id = str(data.get("accept_no") or f"{stamp}-001")
    return [Task(task_id=task_id, act=act, bill=bill)]


def load_tasks(path: str | Path, act: str = "委托单") -> list[Task]:
    """Convert an Excel workbook into runnable local tasks.

    The real ``药监委托单`` template is detected first and parsed as one order;
    the original five-sheet simulation workbook keeps its existing loader.
    """
    if is_order_workbook(path):
        return load_order_tasks(path, act=act)

    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    return [
        Task(task_id=f"{stamp}-{index:03d}", act=act, bill=bill)
        for index, bill in enumerate(load_bills(path), start=1)
    ]

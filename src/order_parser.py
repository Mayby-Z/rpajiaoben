"""Parse the real drug-testing order workbook into canonical JSON.

The input is the laboratory's ``药监委托单.xls/.xlsx`` template.  The program
never drives the web page directly from worksheet cells: callers first convert
the workbook with :func:`excel_to_order_json`, persist/inspect that JSON, and
only then map ``field_values`` onto web selectors.

The extractor is label-driven rather than relying on a fixed application number
as sheet name.  Merged cells are expanded so values can be read from any anchor
inside a merged range.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "drug-order-form/v1"

# Cells that are sub-labels or visual fillers, never field values.
_SKIP_VALUES = {
    "",
    "/",
    "／",
    "-",
    "—",
    "中文",
    "外文",
    "名称",
    "地址",
    "联系人",
    "联系电话",
    "电话",
    "邮编",
    "传真",
    "生产国",
    "工厂地址",
    "生产工厂",
}

_TOP_FIELDS: dict[str, tuple[str, ...]] = {
    "product_name": ("样品中文名称", "样品名称"),
    "product_spec": ("样品规格", "规格"),
    "sample_num": ("样品数量", "数量"),
    "color_state": ("颜色和物态", "颜色物态", "性状"),
    "product_category": ("产品类别",),
    "lot_no": ("生产日期或批号", "生产批号", "批号"),
    "life_time": ("保质期或限期使用日期", "保质期或限期使用日期", "保质期", "有效期"),
    "storage": ("保存条件",),
    "test_requirement": ("检验要求",),
    "remark": ("备注",),
    "submitter": ("送检者(签字)", "送检者（签字）", "送检者签字", "送检者"),
    "submit_date": ("送检日期",),
}

_SECTION_FIELDS: dict[str, tuple[str, ...]] = {
    "name": ("名称", "委托企业名称", "企业名称", "生产工厂"),
    "address": ("地址", "工厂地址", "企业地址"),
    "contact": ("联系人",),
    "phone": ("联系电话", "电话"),
}


def _norm(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\n", "").replace("\r", "").replace(" ", "").replace("　", "")
    text = text.replace(":", "").replace("：", "").strip()
    return text


def _clean(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r", "\n").strip()
    # Excel often repeats a merged value; keep the visible text compact.
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    return "\n".join(lines) if lines else text.strip()


def _is_meaningful(value: str) -> bool:
    normalized = _norm(value)
    if not normalized:
        return False
    if normalized in {_norm(item) for item in _SKIP_VALUES}:
        return False
    return True


def _read_xls_grid(path: Path) -> tuple[list[list[Any]], list[tuple[int, int, int, int]], str]:
    import xlrd

    book = xlrd.open_workbook(str(path))
    sheet = _choose_xls_sheet(book)
    grid = [[sheet.cell_value(r, c) for c in range(sheet.ncols)] for r in range(sheet.nrows)]
    return grid, list(sheet.merged_cells), sheet.name


def _choose_xls_sheet(book: Any) -> Any:
    for sheet in book.sheets():
        for r in range(sheet.nrows):
            for c in range(sheet.ncols):
                if "化妆品注册和备案检验申请表" in str(sheet.cell_value(r, c)):
                    return sheet
    # The exported form is commonly the second sheet and named by apply number.
    if book.nsheets >= 2:
        return book.sheet_by_index(1)
    return book.sheet_by_index(0)


def _read_xlsx_grid(path: Path) -> tuple[list[list[Any]], list[tuple[int, int, int, int]], str]:
    from openpyxl import load_workbook

    workbook = load_workbook(str(path), data_only=True, read_only=False)
    worksheet = None
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows(values_only=True):
            if any("化妆品注册和备案检验申请表" in str(cell or "") for cell in row):
                worksheet = sheet
                break
        if worksheet is not None:
            break
    if worksheet is None:
        worksheet = workbook.worksheets[1] if len(workbook.worksheets) >= 2 else workbook.active

    grid = [list(row) for row in worksheet.iter_rows(values_only=True)]
    merges: list[tuple[int, int, int, int]] = []
    for region in worksheet.merged_cells.ranges:
        # openpyxl is 1-based and inclusive; convert to xlrd-like half-open.
        merges.append(
            (region.min_row - 1, region.max_row, region.min_col - 1, region.max_col)
        )
    return grid, merges, worksheet.title


def _expand_merges(
    grid: list[list[Any]], merges: list[tuple[int, int, int, int]]
) -> list[list[Any]]:
    rows = len(grid)
    cols = max((len(row) for row in grid), default=0)
    normalized = [row + [""] * (cols - len(row)) for row in grid]
    for rlo, rhi, clo, chi in merges:
        if rlo >= rows or clo >= cols:
            continue
        anchor = normalized[rlo][clo]
        for r in range(rlo, min(rhi, rows)):
            for c in range(clo, min(chi, cols)):
                # Do not overwrite residual values Excel keeps outside anchor.
                if not _is_meaningful(str(normalized[r][c])) and _is_meaningful(str(anchor)):
                    normalized[r][c] = anchor
    return normalized


def _find_label_cells(grid: list[list[Any]], aliases: tuple[str, ...]) -> list[tuple[int, int]]:
    wanted = {_norm(alias) for alias in aliases}
    found: list[tuple[int, int]] = []
    for r, row in enumerate(grid):
        for c, value in enumerate(row):
            normalized = _norm(value)
            if not normalized:
                continue
            if normalized in wanted:
                found.append((r, c))
            elif any(
                alias and len(alias) >= 3 and alias in normalized and len(normalized) <= len(alias) + 6
                for alias in wanted
            ):
                found.append((r, c))
    return found


def _value_right(grid: list[list[Any]], r: int, c: int) -> str:
    if r >= len(grid):
        return ""
    row = grid[r]
    for cc in range(c + 1, len(row)):
        value = _clean(row[cc])
        if _is_meaningful(value):
            return value
    return ""


def _find_field_value(
    grid: list[list[Any]],
    aliases: tuple[str, ...],
    row_start: int = 0,
    row_end: int | None = None,
) -> tuple[str, tuple[int, int] | None]:
    end = len(grid) if row_end is None else min(row_end, len(grid))
    for r, c in _find_label_cells(grid, aliases):
        if r < row_start or r >= end:
            continue
        value = _value_right(grid, r, c)
        if value:
            return value, (r, c)
    return "", None


def _find_first_column_row(grid: list[list[Any]], keyword: str) -> int | None:
    for r, row in enumerate(grid):
        first = _norm(row[0] if row else "")
        if keyword in first:
            return r
    return None


def _extract_section(
    grid: list[list[Any]], start: int | None, end: int | None
) -> dict[str, str]:
    result = {key: "" for key in _SECTION_FIELDS}
    if start is None:
        return result
    stop = len(grid) if end is None else end
    for r in range(start, stop):
        row = grid[r] if r < len(grid) else []
        for c, cell in enumerate(row):
            normalized = _norm(cell)
            if not normalized:
                continue
            for key, aliases in _SECTION_FIELDS.items():
                if result[key]:
                    continue
                if any(normalized == _norm(alias) for alias in aliases):
                    value = _value_right(grid, r, c)
                    if value:
                        result[key] = value
    return result


def _split_test_items(text: str) -> list[str]:
    if not text:
        return []
    parts = re.split(r"[、,，;；\n\r]+", text)
    return [part.strip() for part in parts if part.strip()]


def _normalize_compact_date(value: str) -> str:
    text = value.strip()
    match = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", text)
    if match:
        y, m, d = match.groups()
        return f"{y}-{m}-{d}"
    return text


def _dedupe_repeated_category(value: str) -> str:
    text = re.sub(r"\s+", " ", value).strip()
    match = re.fullmatch(r"(.+?)\s+\1", text)
    return match.group(1) if match else text


def _extract_accept_no(grid: list[list[Any]]) -> str:
    for row in grid:
        for value in row:
            match = re.search(r"申请编号[:：]?\s*([A-Za-z0-9_-]+)", str(value or ""))
            if match:
                return match.group(1)
    return ""


def excel_to_order_json(path: str | Path) -> dict[str, Any]:
    """Convert one order workbook to a canonical JSON-compatible dict."""
    file_path = Path(path)
    suffix = file_path.suffix.lower()
    if suffix == ".xls":
        raw_grid, merges, sheet_name = _read_xls_grid(file_path)
    elif suffix in {".xlsx", ".xlsm"}:
        raw_grid, merges, sheet_name = _read_xlsx_grid(file_path)
    else:
        raise ValueError(f"不支持的委托单格式：{suffix}")

    grid = _expand_merges(raw_grid, merges)

    positions: dict[str, tuple[int, int] | None] = {}
    values: dict[str, str] = {}
    for key, aliases in _TOP_FIELDS.items():
        value, position = _find_field_value(grid, aliases)
        values[key] = value
        positions[key] = position

    sender_start = _find_first_column_row(grid, "送检单位")
    producer_start = _find_first_column_row(grid, "生产企业")
    responsible_start = _find_first_column_row(grid, "境内责任人")
    remark_start = positions.get("remark")[0] if positions.get("remark") else None

    sender_end = producer_start or responsible_start or remark_start
    producer_end = responsible_start or remark_start or len(grid)
    sender = _extract_section(grid, sender_start, sender_end)
    producer = _extract_section(grid, producer_start, producer_end)

    if values.get("life_time"):
        values["life_time"] = _normalize_compact_date(values["life_time"])
    if values.get("product_category"):
        values["product_category"] = _dedupe_repeated_category(values["product_category"])

    test_requirement = values.get("test_requirement", "")
    test_items = _split_test_items(test_requirement)
    accept_no = _extract_accept_no(grid)

    field_values = {
        "product_name": values.get("product_name", ""),
        "product_type1": values.get("product_category", ""),
        "product_spec": values.get("product_spec", ""),
        "sample_num": values.get("sample_num", ""),
        "color_state": values.get("color_state", ""),
        "lot_no": values.get("lot_no", ""),
        "life_time": values.get("life_time", ""),
        "storage": values.get("storage", ""),
        "sender": sender.get("name", ""),
        "sender_address": sender.get("address", ""),
        "sender_contact": sender.get("contact", ""),
        "sender_phone": sender.get("phone", ""),
        "producer": producer.get("name", ""),
        "producer_address": producer.get("address", ""),
        "producer_contact": producer.get("contact", ""),
        "producer_phone": producer.get("phone", ""),
        "lab": "",
        "test_requirement": test_requirement,
        "remark": values.get("remark", ""),
        "submitter": values.get("submitter", "") or sender.get("contact", ""),
        "apply_date": values.get("submit_date", ""),
    }

    return {
        "schema": SCHEMA_VERSION,
        "source_file": file_path.name,
        "sheet_name": sheet_name,
        "accept_no": accept_no,
        "sections": {
            "sender": sender,
            "producer": producer,
        },
        "test_items": test_items,
        "field_values": field_values,
        "positions": {
            key: list(position) if position else None for key, position in positions.items()
        },
    }


def order_json_to_bill(data: dict[str, Any]) -> Any:
    """Map canonical order JSON onto the existing automation ``Bill`` model."""
    from .models import Bill, OemItem, TestItem

    fields = data.get("field_values", {}) if isinstance(data, dict) else {}
    test_items = data.get("test_items", []) if isinstance(data, dict) else []
    producer_name = fields.get("producer", "") or fields.get("sender", "")
    producer_address = fields.get("producer_address", "") or fields.get("sender_address", "")

    oem = OemItem(
        sample_specifications=fields.get("product_spec", ""),
        sample_num=fields.get("sample_num", ""),
        color_and_state=fields.get("color_state", ""),
        lot_no=fields.get("lot_no", ""),
        life_time=fields.get("life_time", ""),
        storage=fields.get("storage", ""),
        enterprise_name=producer_name,
        address=producer_address,
        laboratories=fields.get("lab", ""),
    )
    return Bill(
        product_name=fields.get("product_name", ""),
        product_category=fields.get("product_type1", ""),
        other_requirements=fields.get("remark", ""),
        wt_submitter=fields.get("submitter", "") or fields.get("sender_contact", ""),
        enterprise_name=producer_name,
        residence=producer_address,
        sender_name=fields.get("sender", ""),
        sender_address=fields.get("sender_address", ""),
        sender_contact=fields.get("sender_contact", ""),
        sender_phone=fields.get("sender_phone", ""),
        producer_contact=fields.get("producer_contact", ""),
        producer_phone=fields.get("producer_phone", ""),
        apply_date=fields.get("apply_date", ""),
        oem_items=[oem],
        test_items=[TestItem(test_item=str(name)) for name in test_items if str(name).strip()],
    )


def is_order_workbook(path: str | Path) -> bool:
    """Detect the laboratory order template without raising for old files."""
    file_path = Path(path)
    suffix = file_path.suffix.lower()
    if suffix not in {".xls", ".xlsx", ".xlsm"}:
        return False
    try:
        if suffix == ".xls":
            import xlrd

            book = xlrd.open_workbook(str(file_path))
            names = book.sheet_names()
            if "数据导入格式" in names:
                return True
            for sheet in book.sheets():
                for r in range(min(sheet.nrows, 5)):
                    for c in range(sheet.ncols):
                        if "化妆品注册和备案检验申请表" in str(sheet.cell_value(r, c)):
                            return True
            return False
        else:
            from openpyxl import load_workbook

            workbook = load_workbook(str(file_path), read_only=True, data_only=True)
            try:
                if "数据导入格式" in workbook.sheetnames:
                    return True
                for worksheet in workbook.worksheets:
                    for row in worksheet.iter_rows(min_row=1, max_row=5, values_only=True):
                        if any("化妆品注册和备案检验申请表" in str(cell or "") for cell in row):
                            return True
                return False
            finally:
                workbook.close()
    except Exception:
        return False

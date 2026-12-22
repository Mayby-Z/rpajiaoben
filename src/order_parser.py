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
from datetime import datetime
from pathlib import Path
from typing import Any

from .workbook_reader import WORKBOOK_SUFFIXES, read_sheets

SCHEMA_VERSION = "drug-order-form/v1"
BATCH_SCHEMA_VERSION = "drug-order-batch/v1"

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
        product_used_method=fields.get("product_used_method", ""),
        wt_product_category1=fields.get("product_type2", ""),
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


# ---------------------------------------------------------------------------
# 批量导入模板：委托数据导入模板.xlsx
#
# 《委托单》sheet 前 3 行是分组表头，第 4 行起每行一个产品。解析层把每一行
# 转成与单张委托单完全一致的 canonical JSON（field_values / test_items），
# 后续字段映射、网页填写全部复用既有 JSON 通道，不直接耦合单元格。
# ---------------------------------------------------------------------------

BATCH_SHEET_NAME = "委托单"
_BATCH_HEADER_MARKER = "本地下单"  # 表头第 1 行 A1：“1.本地下单&药监委托单”
_BATCH_DATA_START_ROW = 3  # 0-based：Excel 第 4 行开始是数据

# 0-based 列号 → 逻辑字段（与表头第 2/3 行一一对应）
_BATCH_COLUMNS: dict[str, int] = {
    "publish": 0,             # A 0:只内部下单 1:发布药监委托单
    "lab": 1,                 # B 检测机构
    "sender": 2,              # C 委托企业名称
    "account": 3,             # D 账号
    "password": 4,            # E 密码
    "submitter": 5,           # F 送检人
    "producer": 6,            # G 生产工厂
    "producer_address": 7,    # H 工厂地址
    "formula_file": 8,        # I 配方文件ID
    "product_type1": 9,       # J 产品类别（一级）
    "product_type2": 10,      # K 产品类别（二级）
    "brand": 11,              # L 商标
    "product_name": 12,       # M 名称
    "product_spec": 13,       # N 规格
    "color_state": 14,        # O 颜色和物态
    "product_used_method": 15,  # P 使用方法和注意事项
    "sample_num": 16,         # Q 样品数量
    "is_trial": 17,           # R 样品是试制品
    "lot_no": 18,             # S 生产日期或批号
    "life_time": 19,          # T 保质期或限期使用日期
    "storage": 20,            # U 保存条件
    "base_package": 22,       # W 基础九项-项目
    "microbe_split": 23,      # X 微生物（分检/混检）
    "physics_split": 24,      # Y 理化（分检/混检）
    "extra_test": 25,         # Z 加测项
    "full_test_class1": 26,   # AA 全检项目-分类1
    "full_test_class2": 27,   # AB 全检项目-分类2
    "full_test_group": 28,    # AC 全检项目-分组
    "efficacy": 29,           # AD 功效
    "remark": 30,             # AE 备注（每一份报告的备注）
    "split_non_special": 31,  # AF 报告拆分-非特
    "split_circulation": 32,  # AG 报告拆分-流通全检
    "report_test_items": 33,  # AH 报告拆分-检测项目
    "amount_test_items": 34,  # AI 金额-检测项目
    "amount_extra": 35,       # AJ 金额-加测
    "amount_efficacy": 36,    # AK 金额-功效
    "amount_total": 37,       # AL 总金额
}

# 套餐名 → 检验类型弹窗里的明细叶子项目。
# “九项”展开口径与旧委托单实测通过的 9 个项目完全一致。
_BATCH_PACKAGE_ITEMS: dict[str, tuple[str, ...]] = {
    "九项": (
        "菌落总数", "霉菌和酵母菌", "耐热大肠菌群", "金黄色葡萄球菌",
        "铜绿假单胞菌", "汞", "铅", "砷", "镉",
    ),
    "微生物": (
        "菌落总数", "霉菌和酵母菌", "耐热大肠菌群", "金黄色葡萄球菌",
        "铜绿假单胞菌",
    ),
    "重金属项目": ("汞", "铅", "砷", "镉"),
}


def _batch_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return _clean(value)


def _expand_batch_test_names(text: str) -> list[str]:
    """Split a test-item cell and expand package names into leaf items."""
    names: list[str] = []
    for part in _split_test_items(text):
        if part in _BATCH_PACKAGE_ITEMS:
            names.extend(_BATCH_PACKAGE_ITEMS[part])
        else:
            names.append(part)
    seen: set[str] = set()
    unique: list[str] = []
    for name in names:
        if name not in seen:
            seen.add(name)
            unique.append(name)
    return unique


def is_batch_import_workbook(path: str | Path) -> bool:
    """Detect the multi-row 委托数据导入模板 without raising for other files."""
    file_path = Path(path)
    if file_path.suffix.lower() not in WORKBOOK_SUFFIXES:
        return False
    try:
        sheets = read_sheets(file_path)
    except Exception:
        return False
    if BATCH_SHEET_NAME not in sheets:
        return False
    for row in sheets[BATCH_SHEET_NAME][:3]:
        if any(_BATCH_HEADER_MARKER in str(cell or "") for cell in row):
            return True
    return False


def excel_to_batch_order_json(path: str | Path) -> list[dict[str, Any]]:
    """Convert every product row of the batch template into canonical JSON.

    Each returned dict has the same ``field_values`` / ``test_items`` shape as
    :func:`excel_to_order_json`, so ``order_json_to_bill`` and the whole fill
    pipeline work unchanged. One dict = one product row = one fill task.
    """
    file_path = Path(path)
    sheets = read_sheets(file_path)
    if BATCH_SHEET_NAME not in sheets:
        raise ValueError(f"批量模板缺少 Sheet《{BATCH_SHEET_NAME}》：{file_path.name}")
    grid = sheets[BATCH_SHEET_NAME]

    results: list[dict[str, Any]] = []
    for row_index in range(_BATCH_DATA_START_ROW, len(grid)):
        row = grid[row_index]

        def cell(key: str) -> str:
            col = _BATCH_COLUMNS[key]
            return _batch_text(row[col]) if col < len(row) else ""

        product_name = cell("product_name")
        if not product_name:
            continue  # 空行/未填产品的行跳过

        excel_row = row_index + 1  # 1-based Excel 行号，便于回查
        formula_file = re.sub(r"[√✓\s]+$", "", cell("formula_file"))
        formula_stem = re.sub(r"\.(xls|xlsx|xlsm)$", "", formula_file, flags=re.I)
        accept_no = formula_stem or f"row{excel_row:03d}"

        # 检测项目：优先报告拆分列 AH，其次金额区 AI，最后用 基础套餐+加测 组合。
        test_text = (
            cell("report_test_items")
            or cell("amount_test_items")
            or "、".join(part for part in (cell("base_package"), cell("extra_test")) if part)
        )
        test_items = _expand_batch_test_names(test_text)
        life_time = _normalize_compact_date(cell("life_time"))

        sender = {"name": cell("sender"), "address": "", "contact": "", "phone": ""}
        producer = {
            "name": cell("producer"),
            "address": cell("producer_address"),
            "contact": "",
            "phone": "",
        }
        field_values = {
            "product_name": product_name,
            "product_type1": cell("product_type1"),
            "product_type2": cell("product_type2"),
            "product_spec": cell("product_spec"),
            "sample_num": cell("sample_num"),
            "color_state": cell("color_state"),
            "lot_no": cell("lot_no"),
            "life_time": life_time,
            "storage": cell("storage"),
            "sender": sender["name"],
            "sender_address": sender["address"],
            "sender_contact": sender["contact"],
            "sender_phone": sender["phone"],
            "producer": producer["name"],
            "producer_address": producer["address"],
            "producer_contact": producer["contact"],
            "producer_phone": producer["phone"],
            "lab": cell("lab"),
            "test_requirement": "、".join(test_items),
            "remark": cell("remark"),
            "submitter": cell("submitter"),
            "apply_date": "",
            "product_used_method": cell("product_used_method"),
        }
        results.append(
            {
                "schema": BATCH_SCHEMA_VERSION,
                "source_file": file_path.name,
                "sheet_name": BATCH_SHEET_NAME,
                "accept_no": accept_no,
                "row_number": excel_row,
                "sections": {"sender": sender, "producer": producer},
                "test_items": test_items,
                "field_values": field_values,
                "batch_extras": {
                    "publish": cell("publish"),
                    "account": cell("account"),
                    "password": cell("password"),
                    "formula_file_id": formula_file,
                    "brand": cell("brand"),
                    "is_trial": cell("is_trial"),
                    "base_package": cell("base_package"),
                    "microbe_split": cell("microbe_split"),
                    "physics_split": cell("physics_split"),
                    "extra_test": cell("extra_test"),
                    "full_test_class1": cell("full_test_class1"),
                    "full_test_class2": cell("full_test_class2"),
                    "full_test_group": cell("full_test_group"),
                    "efficacy": cell("efficacy"),
                    "split_non_special": cell("split_non_special"),
                    "split_circulation": cell("split_circulation"),
                    "amount_total": cell("amount_total"),
                },
            }
        )
    return results

"""Parse the NMPA 化妆品配方表 workbook (配方表) into structured formula sheets.

Accepted layouts (both the current NMPA export and the legacy 化妆品检验-配方表):

    row 0 (optional): 标题，如「配方表」/「化妆品检验-配方表」
    header row:       原料序号 | 标准中文名称 | INCI名称 | 原料含量(%) |
                      原料中成分含量(%) | 实际成分含量(%) | 主要使用目的(必填) | 备注 | ...
    data rows:        一行一种原料

每个 sheet 视为一个配方，sheet 名即站点里的「配方N名称」；多个配方请用多个
sheet 保存（与站点「导入配方时，如有多个配方，请以多个sheet页形式保存」一致）。
支持 .xls / .xlsx / .xlsm（通过 ``workbook_reader.read_sheets`` 按文件头分派）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .models import FormulaRow, FormulaSheet
from .workbook_reader import read_sheets


class FormulaFormatError(ValueError):
    """Raised when the workbook does not contain a recognizable 配方表."""


# 表头通常在第一/第二行（标题行之后），最多向下扫 8 行。
_HEADER_SCAN_ROWS = 8
_SKIP_NAME_WORDS = ("合计", "总计", "小计")


def _norm(value: Any) -> str:
    if value is None:
        return ""
    return "".join(str(value).split())


def _num_text(value: Any) -> str:
    """把 Excel 数值归一化成站点接受的数字文本：41.0 -> "41"，0.50 -> "0.5"."""
    if value is None or isinstance(value, bool):
        return "1" if value is True else ("" if value is None else "0")
    text = str(value).strip().replace("%", "").strip()
    if not text:
        return ""
    try:
        number = float(text)
    except ValueError:
        return text
    if number.is_integer():
        return str(int(number))
    return ("%.10f" % number).rstrip("0").rstrip(".")


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return _num_text(value)
    return str(value).strip()


def _classify(text: str) -> str | None:
    """Map one header cell to a FormulaRow field name (None = ignore)."""
    t = _norm(text).replace("（", "(").replace("）", ")")
    if not t:
        return None
    if "标准中文名称" in t or t == "中文名称":
        return "cname"
    if "INCI" in t.upper():
        return "inci"
    if "原料中成" in t:  # 原料中成分含量 / 原料中成份含量
        return "compound_per"
    if "实际成" in t:  # 实际成分含量 / 实际成份含量
        return "actual_per"
    if "原料含量" in t:
        return "content"
    if "使用目的" in t:
        return "purpose"
    if "备注" in t:
        return "remark"
    if "序号" in t:
        return "seq"
    return None


def _map_header(row: list[Any]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for index, cell in enumerate(row):
        key = _classify(_text(cell))
        if key and key not in mapping:
            mapping[key] = index
    return mapping


def _cell(row: list[Any], index: int | None) -> Any:
    if index is None or index >= len(row):
        return None
    return row[index]


def parse_formula_sheets(path: str | Path) -> list[FormulaSheet]:
    """Read *path* and return every formula found (one FormulaSheet per sheet)."""
    file_path = Path(path)
    try:
        sheets = read_sheets(file_path)
    except Exception as exc:  # 文件损坏 / 非 Excel / 不支持的格式
        raise FormulaFormatError(f"无法读取《{file_path.name}》：{exc}") from exc

    formulas: list[FormulaSheet] = []
    for sheet_name, rows in sheets.items():
        header_index = -1
        mapping: dict[str, int] = {}
        for i, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
            candidate = _map_header(row)
            if "cname" in candidate and ("inci" in candidate or "content" in candidate or "purpose" in candidate):
                header_index, mapping = i, candidate
                break
        if header_index < 0:
            continue  # 说明/选项等非配方 sheet

        name = str(sheet_name or "").strip() or f"配方{len(formulas) + 1}"
        items: list[FormulaRow] = []
        for offset, row in enumerate(rows[header_index + 1:], start=header_index + 2):
            cname = _text(_cell(row, mapping.get("cname")))
            inci = _text(_cell(row, mapping.get("inci")))
            content = _num_text(_cell(row, mapping.get("content")))
            compound = _num_text(_cell(row, mapping.get("compound_per")))
            actual = _num_text(_cell(row, mapping.get("actual_per")))
            purpose = _text(_cell(row, mapping.get("purpose")))
            remark = _text(_cell(row, mapping.get("remark")))
            if not any((cname, inci, content, compound, actual, purpose, remark)):
                continue  # 空行
            if not cname or cname.startswith(_SKIP_NAME_WORDS):
                continue  # 合计行或合并单元格的延续行不是原料行
            if not purpose:
                raise FormulaFormatError(
                    f"配方《{name}》第 {offset} 行「{cname}」缺少使用目的（站点要求必填），"
                    f"请补充「主要使用目的」列后再拖入"
                )
            items.append(
                FormulaRow(
                    cname=cname,
                    inci=inci,
                    content=content,
                    compound_per=compound,
                    actual_per=actual,
                    purpose=purpose,
                    remark=remark,
                )
            )
        if items:
            formulas.append(FormulaSheet(name=name[:100], rows=items))

    if not formulas:
        raise FormulaFormatError(
            f"《{file_path.name}》里没有识别到配方表：工作表需包含「标准中文名称」「INCI名称」"
            f"「原料含量」「主要使用目的」等表头列"
        )
    return formulas
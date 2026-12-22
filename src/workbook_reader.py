"""Uniform read-only workbook access for .xlsx / .xlsm / .xls data sources.

openpyxl can only read the OOXML formats (.xlsx/.xlsm); legacy BIFF .xls
files must go through xlrd.  Every sheet is returned as a plain 2-D row grid
so the parsers in ``order_parser`` / ``excel_loader`` stay format-agnostic.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

WORKBOOK_SUFFIXES = {".xlsx", ".xlsm", ".xls"}

_OLE2_MAGIC = b"\xd0\xcf\x11\xe0"
_ZIP_MAGIC = b"PK\x03\x04"


def read_sheets(path: str | Path) -> dict[str, list[list[Any]]]:
    """Return ``{sheet_name: rows}`` for a workbook of any supported suffix.

    Detection is based on the file's magic bytes rather than the extension
    alone, so a renamed .xlsx/.xls still opens through the right reader.
    """
    file_path = Path(path)
    suffix = file_path.suffix.lower()
    if suffix not in WORKBOOK_SUFFIXES:
        raise ValueError(f"不支持的 Excel 格式：{file_path.suffix or '无扩展名'}")
    try:
        with open(file_path, "rb") as fh:
            head = fh.read(8)
    except OSError as exc:
        raise ValueError(f"无法打开文件：{exc}") from exc
    if head.startswith(_OLE2_MAGIC):
        return _read_xls_sheets(file_path)
    if head.startswith(_ZIP_MAGIC):
        return _read_xlsx_sheets(file_path)
    raise ValueError(
        "文件内容不是标准的 Excel 工作簿（可能是改扩展名的网页表格），"
        "请用 Excel 打开后另存为 .xlsx 再拖入"
    )


def _read_xlsx_sheets(file_path: Path) -> dict[str, list[list[Any]]]:
    from openpyxl import load_workbook

    workbook = load_workbook(str(file_path), data_only=True, read_only=True)
    try:
        sheets: dict[str, list[list[Any]]] = {}
        for worksheet in workbook.worksheets:
            sheets[worksheet.title] = [
                list(row) for row in worksheet.iter_rows(values_only=True)
            ]
        return sheets
    finally:
        workbook.close()


def _read_xls_sheets(file_path: Path) -> dict[str, list[list[Any]]]:
    import xlrd

    book = xlrd.open_workbook(str(file_path))
    sheets: dict[str, list[list[Any]]] = {}
    for sheet in book.sheets():
        rows: list[list[Any]] = []
        for r in range(sheet.nrows):
            row: list[Any] = []
            for c in range(sheet.ncols):
                cell = sheet.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        value: Any = xlrd.xldate_as_datetime(cell.value, book.datemode)
                    except Exception:
                        value = cell.value
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    value = bool(cell.value)
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    value = ""
                else:
                    value = cell.value
                row.append(value)
            rows.append(row)
        sheets[sheet.name] = rows
    return sheets
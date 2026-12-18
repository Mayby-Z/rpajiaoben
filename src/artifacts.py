"""Generate clearly-labelled local demo artifacts.

The PDF and formula workbook are simulated placeholders. They are generated
from the selected Excel data and used only by the local demo workflow.
"""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

from .models import Bill


def generate_manual_pdf(bill: Bill, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"产品使用说明书_{bill.product_name or '演示产品'}_模拟.pdf"
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    pdf = canvas.Canvas(str(path), pagesize=A4)
    width, height = A4
    pdf.setFont("STSong-Light", 16)
    pdf.drawString(72, height - 72, "产品使用说明书（本地演示模拟文件）")
    pdf.setFont("STSong-Light", 11)
    lines = [
        f"产品名称：{bill.product_name}",
        f"使用方法：{bill.product_used_method or '（待后续数据源补充）'}",
        f"保存条件：{bill.oem_items[0].storage if bill.oem_items else ''}",
        "说明：本文件由本地演示流程自动生成，仅用于流程验证，不是真实申报材料。",
    ]
    y = height - 110
    for line in lines:
        pdf.drawString(72, y, line[:110])
        y -= 24
    pdf.showPage()
    pdf.save()
    return path


def generate_formula_excel(bill: Bill, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"配方导入_{bill.product_name or '演示产品'}_模拟.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "配方"
    sheet.append(
        [
            "产品名称",
            "配方名称",
            "成分名称",
            "INCI名称",
            "原料含量(%)",
            "复配含量(%)",
            "实际含量(%)",
            "使用目的",
            "备注",
        ]
    )
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")
    for item in bill.formula_items:
        sheet.append(
            [
                bill.product_name,
                item.formula_name,
                item.composition_name,
                item.composition_inci,
                item.raw_per,
                item.compounding_per,
                item.actual_per,
                item.purpose,
                item.memo,
            ]
        )
    if not bill.formula_items:
        sheet.append([bill.product_name, "模拟配方", "水", "Water", "100", "100", "100", "溶剂", "演示数据"])
    sheet.column_dimensions["A"].width = 24
    sheet.column_dimensions["C"].width = 22
    sheet.column_dimensions["D"].width = 22
    workbook.save(path)
    return path

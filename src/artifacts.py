"""Generate the local artifacts that the RPA flow uploads to the real site.

The manual PDF mirrors the legacy ``GCMS_AddOrderForm.generatePDF`` output:
a "产品使用说明书" title followed by the product's usage method.
"""

from __future__ import annotations

import os
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from reportlab.lib.pagesizes import A4, letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm, inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from .models import Bill


def _register_manual_font() -> str:
    """Register SimSun like the legacy workflow, with a safe fallback."""
    candidates = [
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "simsun.ttc",
        Path("simsun.ttc"),
    ]
    for font_path in candidates:
        try:
            if font_path.exists():
                pdfmetrics.registerFont(TTFont("SimSun", str(font_path)))
                return "SimSun"
        except Exception:
            continue
    # Fallback: built-in CID font so PDF generation never blocks the workflow.
    try:
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        return "STSong-Light"
    except Exception:
        return "Helvetica"


def generate_manual_pdf(bill: Bill, output_dir: Path) -> Path:
    """Generate the same 产品使用说明书 PDF as the legacy workflow."""
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "说明书.pdf"
    font_name = _register_manual_font()

    doc = SimpleDocTemplate(str(path), pagesize=letter)
    styles = getSampleStyleSheet()
    styles["Normal"].fontName = font_name
    styles["Title"].fontName = font_name

    title_text = "产品使用说明书"
    text_content = f"  使用方法：{escape(bill.product_used_method or '')}"

    story = [
        Paragraph(title_text, style=styles["Title"]),
        Spacer(1, 0.25 * inch),
        Paragraph(text_content, style=styles["Normal"]),
    ]
    doc.build(story)
    return path


def _register_usage_font() -> str:
    """Register an embedded Chinese font (YaHei like the sample), with fallbacks."""
    fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = [
        (fonts_dir / "msyh.ttc", "MSYH", 0),
        (fonts_dir / "simhei.ttf", "SimHei", None),
        (fonts_dir / "simsun.ttc", "SimSun", 0),
    ]
    for font_path, name, index in candidates:
        try:
            if font_path.exists():
                if index is None:
                    pdfmetrics.registerFont(TTFont(name, str(font_path)))
                else:
                    pdfmetrics.registerFont(TTFont(name, str(font_path), subfontIndex=index))
                return name
        except Exception:
            continue
    try:
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        return "STSong-Light"
    except Exception:
        return "Helvetica"


def generate_usage_pdf(bill: Bill, output_dir: Path) -> Path:
    """生成 使用方法.pdf：仅保留使用方法段落（不再输出注意事项）。

    排版与用户样例一致：无标题、纯文本段落，嵌入中文字体保证任意设备可读。
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "使用方法.pdf"
    font_name = _register_usage_font()
    content = (bill.product_used_method or "").strip()

    doc = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=2.2 * cm,
        rightMargin=2.2 * cm,
        topMargin=2.5 * cm,
        bottomMargin=2.5 * cm,
    )
    style = ParagraphStyle(
        "UsageCN", fontName=font_name, fontSize=12, leading=22, spaceAfter=10
    )
    story = [
        Paragraph(f"使用方法：{escape(content)}", style),
    ]
    doc.build(story)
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

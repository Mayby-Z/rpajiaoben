"""Typed data models for the offline order workflow simulator."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class OemItem:
    """One production/entrustment row."""

    sample_specifications: str = ""
    sample_num: str = ""
    color_and_state: str = ""
    lot_no: str = ""
    life_time: str = ""
    storage: str = ""
    enterprise_name: str = ""
    address: str = ""
    laboratories: str = ""


@dataclass
class FormulaItem:
    """One ingredient row."""

    formula_name: str = ""
    composition_name: str = ""
    composition_inci: str = ""
    raw_per: str = ""
    compounding_per: str = ""
    actual_per: str = ""
    purpose: str = ""
    memo: str = ""


@dataclass
class TestItem:
    """One inspection item row."""

    test_item: str = ""
    ftkc: str = "1"


@dataclass
class FormulaRow:
    """One ingredient row parsed from an uploaded 配方表 (标准 NMPA 配方表)."""

    cname: str = ""         # 标准中文名称
    inci: str = ""          # INCI名称
    content: str = ""       # 原料含量(%)
    compound_per: str = ""  # 原料中成分含量(%)
    actual_per: str = ""    # 实际成分含量(%)
    purpose: str = ""       # 主要使用目的
    remark: str = ""        # 备注


@dataclass
class FormulaSheet:
    """One formula parsed from one sheet of the uploaded 配方表 (sheet 名 = 配方名称)."""

    name: str = ""
    rows: list[FormulaRow] = field(default_factory=list)


@dataclass
class Attachment:
    """Local attachment reference; no upload is performed."""

    product_name: str = ""
    kind: str = ""
    path: str = ""


@dataclass
class Bill:
    """Normalized product data, equivalent to the old ``TaskData['data']``."""

    product_name: str = ""
    product_used_method: str = ""
    product_category: str = ""
    wt_product_category1: str = ""
    wt_product_category2: str = ""
    other_requirements: str = ""
    wt_submitter: str = ""
    enterprise_name: str = ""
    residence: str = ""
    sender_name: str = ""
    sender_address: str = ""
    sender_contact: str = ""
    sender_phone: str = ""
    producer_contact: str = ""
    producer_phone: str = ""
    apply_date: str = ""
    oem_items: list[OemItem] = field(default_factory=list)
    formula_items: list[FormulaItem] = field(default_factory=list)
    # 通过 GUI「配方文件」区域拖入并识别的配方表（一个 sheet = 一个配方），
    # 用于 step_fill 时自动填写【编辑配方】弹窗；与委托数据里的 formula_items 互不影响。
    formula_sheets: list[FormulaSheet] = field(default_factory=list)
    test_items: list[TestItem] = field(default_factory=list)
    attachments: list[Attachment] = field(default_factory=list)

    def validate(self) -> list[str]:
        """Return hard errors. Empty list means the bill can be processed."""
        errors: list[str] = []
        if not self.product_name:
            errors.append("产品名称不能为空")
        if not self.oem_items:
            errors.append("至少需要一条 OEM 生产信息")
        for index, item in enumerate(self.oem_items, start=1):
            if not item.sample_specifications:
                errors.append(f"OEM 第 {index} 行缺少样品规格")
            if not item.sample_num:
                errors.append(f"OEM 第 {index} 行缺少样品数量")
        return errors

    def warnings(self) -> list[str]:
        """Return non-blocking warnings."""
        warnings: list[str] = []
        if not self.product_used_method:
            warnings.append("使用方法为空，将生成空白说明书")
        if not self.test_items:
            warnings.append("未填写检验项目")
        if not self.formula_items:
            warnings.append("未填写配方数据")
        return warnings

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Task:
    """One local task, equivalent to the old ``TaskData``."""

    task_id: str
    act: str
    bill: Bill

    def to_dict(self) -> dict[str, Any]:
        return {
            "Task_AutoID": self.task_id,
            "Act": self.act,
            "data": self.bill.to_dict(),
        }

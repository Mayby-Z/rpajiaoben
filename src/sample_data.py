"""Generate a mock Excel workbook for first-run demonstrations."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook


def create_sample_workbook(path: str | Path) -> Path:
    """Write a workbook with the five sheets expected by ``excel_loader``."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()

    main = workbook.active
    main.title = "主表"
    main.append(
        [
            "产品名称",
            "使用方法",
            "产品类别1",
            "产品类别2",
            "备注",
            "送检人",
            "生产企业",
            "企业地址",
        ]
    )
    main.append(
        [
            "示例产品A",
            "清洁面部后取适量涂抹，每日两次。",
            "护肤类",
            "乳液",
            "请优先处理",
            "张三",
            "广州示例生物科技有限公司",
            "广州市天河区示例路1号",
        ]
    )
    main.append(
        [
            "示例产品B",
            "洗发后取适量涂抹于发丝，冲洗干净。",
            "洗护类",
            "洗发水",
            "",
            "李四",
            "广州示例生物科技有限公司",
            "广州市天河区示例路1号",
        ]
    )

    oem = workbook.create_sheet("OEM_生产信息")
    oem.append(
        [
            "产品名称",
            "规格",
            "数量",
            "颜色物态",
            "批号",
            "有效期",
            "保存条件",
            "生产企业",
            "地址",
            "检验机构",
        ]
    )
    oem.append(
        [
            "示例产品A",
            "50ml/瓶",
            "3",
            "白色液体",
            "LOT20260101",
            "2028-01-01",
            "常温避光",
            "广州示例生物科技有限公司",
            "自主生产",
            "广东优捷检测科技有限公司",
        ]
    )
    oem.append(
        [
            "示例产品B",
            "200ml/瓶",
            "2",
            "透明液体",
            "LOT20260102",
            "2027-12-31",
            "常温",
            "广州示例生物科技有限公司",
            "自主生产",
            "广东优捷检测科技有限公司",
        ]
    )

    formula = workbook.create_sheet("配方")
    formula.append(
        [
            "产品名称",
            "配方名",
            "标准中文名称",
            "INCI名称",
            "原料含量",
            "原料中成份含量",
            "实际成份含量",
            "使用目的",
            "备注",
        ]
    )
    formula.append(
        ["示例产品A", "配方1", "水", "Water", "80", "100", "80", "溶剂", ""]
    )
    formula.append(
        ["示例产品A", "配方1", "甘油", "Glycerin", "5", "100", "5", "保湿", ""]
    )
    formula.append(
        ["示例产品B", "配方1", "水", "Water", "70", "100", "70", "溶剂", ""]
    )
    formula.append(
        [
            "示例产品B",
            "配方1",
            "椰油酰胺丙基甜菜碱",
            "Cocamidopropyl Betaine",
            "8",
            "30",
            "2.4",
            "表面活性剂",
            "",
        ]
    )

    tests = workbook.create_sheet("检验项目")
    tests.append(["产品名称", "检验项目", "FTKC"])
    tests.append(["示例产品A", "汞", "1"])
    tests.append(["示例产品A", "pH", "1"])
    tests.append(["示例产品A", "菌落总数", "1"])
    tests.append(["示例产品B", "铅", "1"])
    tests.append(["示例产品B", "砷", "1"])

    attachments = workbook.create_sheet("附件")
    attachments.append(["产品名称", "类型", "本地路径"])
    attachments.append(
        ["示例产品A", "说明书", "（模拟器仅记录路径，不读取真实文件）"]
    )
    attachments.append(
        ["示例产品B", "检测报告", "（模拟器仅记录路径，不读取真实文件）"]
    )

    workbook.save(target)
    return target

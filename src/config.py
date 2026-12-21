"""Site configuration and field mapping for the configurable automator."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

FramePath = list[str]

from .models import Bill


@dataclass
class SiteConfig:
    """Everything the automator needs to target a configured site.

    No real government domain is bundled. The user must supply an authorized
    target and its selectors explicitly.
    """

    name: str = "国家药监局政务服务门户登录"
    base_url: str = "https://jyxt.nmpa.gov.cn:9443"
    start_url: str = "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp"
    expected_host: str = "https://jyxt.nmpa.gov.cn"
    iframe_marker: str = ""
    logged_in_selector: str = ""
    demo_auto_login: bool = False
    cdp_url: str = ""
    cdp_ports: list[int] = field(default_factory=lambda: [9222, 9223, 9229, 9333])
    expected_titles: list[str] = field(default_factory=list)
    auto_start_browser: bool = True
    chrome_user_data_dir: str = ""
    # auto: prefer the user's running Chrome (live), fall back to classic CDP
    # classic: scan fixed CDP ports / launch dedicated profile (legacy behavior)
    # live: attach only to the user's running Chrome via remote debugging
    browser_attach_mode: str = "auto"
    browser_channel: str = "chrome"
    browser_user_data_dir: str = ""
    cdp_connect_timeout_ms: int = 90_000
    # Chrome 144+ 每次新 CDP 连接都弹“要允许远程调试吗？”。开启后程序
    # 自动点击“允许”，无需人工介入（关闭则退回手动点击）。
    auto_accept_debug_consent: bool = True
    # 部分政务站点把一次性令牌绑定到可信用户手势（isTrusted）。
    # 开启后所有按钮改用 CDP 原生 Input.dispatchMouseEvent 派发，产生
    # isTrusted:true 的完整 pointer/mouse/click 序列，避免 400 拦截。
    real_mouse_click: bool = True
    frames: dict[str, FramePath] = field(default_factory=dict)
    default_frame: str = ""
    selector_frames: dict[str, str] = field(default_factory=dict)
    selectors: dict[str, str] = field(default_factory=dict)
    # Optional adapter for forms whose dynamic dialogs cannot be handled by
    # plain fill()/select_option(). Empty keeps the original generic flow.
    form_adapter: str = ""
    read_only_fields: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: str | Path) -> "SiteConfig":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        known = {key: value for key, value in payload.items() if key in cls.__dataclass_fields__}
        return cls(**known)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def save(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def build_field_values(bill: Bill) -> dict[str, str]:
    """Flatten a Bill into logical field names used by selector mappings."""
    first_oem = bill.oem_items[0] if bill.oem_items else None
    sender_name = bill.sender_name or bill.enterprise_name
    sender_address = bill.sender_address or bill.residence
    sender_contact = bill.sender_contact or bill.wt_submitter
    values: dict[str, str] = {
        "product_name": bill.product_name,
        "product_category": bill.product_category,
        "product_type1": bill.wt_product_category1,
        "product_type2": bill.wt_product_category2,
        "producer": bill.enterprise_name,
        "producer_address": bill.residence,
        "producer_contact": bill.producer_contact,
        "producer_phone": bill.producer_phone,
        "producer_country": "中国",
        "sender": sender_name,
        "sender_address": sender_address,
        "sender_contact": sender_contact,
        "sender_phone": bill.sender_phone,
        "sender_country": "中国",
        "test_requirement": "、".join(item.test_item for item in bill.test_items if item.test_item),
        "formula": "；".join(
            f"{item.composition_name} {item.actual_per}%"
            for item in bill.formula_items
            if item.composition_name
        ),
        "remark": bill.other_requirements,
        "submitter": bill.wt_submitter,
    }
    if bill.apply_date:
        values["apply_date"] = bill.apply_date
    if first_oem is not None:
        values.update(
            {
                "product_spec": first_oem.sample_specifications,
                "sample_num": first_oem.sample_num,
                "color_state": first_oem.color_and_state,
                "lot_no": first_oem.lot_no,
                "life_time": first_oem.life_time,
                "storage": first_oem.storage,
                "lab": first_oem.laboratories,
            }
        )
    return values

"""Site configuration and field mapping for the configurable automator."""

from __future__ import annotations

import copy
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

FramePath = list[str]

from .models import Bill

# 内置默认站点配置：原 config/jyxt_preset.json 的内容写死在代码里，
# 后续运行（GUI / CLI / exe）默认都用它，不再依赖磁盘上的配置文件。
_BUILTIN_JYXT_PRESET: dict[str, Any] = {
    "name": "国家药监局政务服务门户登录",
    "base_url": "https://jyxt.nmpa.gov.cn:9443",
    "start_url": "https://jyxt.nmpa.gov.cn:9443/jyxt/itownet/menu.do?method=go&path=itownet/hzp_jy/enterprise/hzpEnterpriseApplylist.jsp",
    "expected_host": "https://jyxt.nmpa.gov.cn",
    "iframe_marker": "",
    "logged_in_selector": "",
    "login_gate_enabled": True,
    "login_url": "https://zwfw.nmpa.gov.cn/web/user/login?backUrl=https://zwfw.nmpa.gov.cn/web/ssologin/HZPZCBAJYXXGLXT?returnUrl=/itownet/_framework/main_index.jsp?log=first",
    "logged_in_url_marker": "hzpEnterpriseApplylist.jsp",
    "login_wait_timeout_s": 600,
    "sso_entry_url": "https://zwfw.nmpa.gov.cn/web/ssologin/HZPZCBAJYXXGLXT?returnUrl=/itownet/_framework/main_index.jsp?log=first",
    "portal_host": "zwfw.nmpa.gov.cn",
    "portal_login_form_selector": "#username-2",
    "jyxt_host": "jyxt.nmpa.gov.cn",
    "jyxt_login_path_markers": ["newlogin", "/login", "login.jsp"],
    "menu_iframe_marker": "show_menu_tree.jsp",
    "menu_parent_text": "企业业务办理",
    "menu_item_text": "化妆品检验",
    "main_iframe_id": "mainframe",
    "main_ready_selector": "#cname",
    "legacy_menu_flow": True,
    "menu_max_rounds": 8,
    "demo_auto_login": False,
    "cdp_url": "",
    "cdp_ports": [9222, 9223, 9229, 9333],
    "auto_start_browser": True,
    "chrome_user_data_dir": "",
    "browser_attach_mode": "auto",
    "browser_channel": "chrome",
    "browser_user_data_dir": "",
    "cdp_connect_timeout_ms": 90000,
    "auto_accept_debug_consent": True,
    "real_mouse_click": True,
    "expected_titles": [
        "化妆品注册和备案检验信息管理系统",
        "化妆品注册和备案检验管理信息系统",
        "化妆品注册和备案检验机构信息管理系统",
        "企业检验申请",
    ],
    "frames": {
        "menu": ["iframe[src*='show_menu_tree.jsp']"],
        "main": ["iframe#mainframe"],
    },
    "default_frame": "",
    "selector_frames": {
        "system_link": "menu",
        "search_input": "main",
        "search_no_input": "main",
        "search_product_type": "main",
        "search_button": "main",
        "table_row_selector": "main",
        "continue_link": "main",
        "new_button": "main",
        "total_count_selector": "main",
    },
    "form_adapter": "jyxt_hzp",
    "read_only_fields": ["sender", "sender_address", "apply_date"],
    "selectors": {
        "system_link": "",
        "search_input": "#cname",
        "search_no_input": "#apply_number",
        "search_product_type": "#ptype",
        "search_button": "#search",
        "table_row_selector": "#itoTablelist tr[height]",
        "continue_link": "",
        "new_button": "input[title='化妆品检验申请']",
        "loading_selector": "",
        "total_count_selector": "#totalCount",
        "submit_ready_selector": "",
        "submit_button": "",
        "submit_done_selector": "",
        "success_selector": "",
        "export_button": "",
        "export_dialog": "",
        "export_confirm": "",
        "formula_entry_button": "#editpf",
        "formula_file_input": "",
        "formula_import_button": "",
        "add_test_row_button": "",
        "add_extra_test_button": "",
        "test_item_input": "",
        "org_name_input": "",
        "choose_org_button": "",
        "dialog_close_button": "",
        "result_js": "",
        "product_name": "#cname",
        "product_category": "#mycombox",
        "product_type1": "#product_type",
        "product_type2": "#product_type_child",
        "product_spec": "#norm",
        "sample_num": "#amount",
        "color_state": "#properties",
        "lot_no": "#product_date",
        "life_time": "#limit_time",
        "storage": "#storage",
        "sender": "#apply_name",
        "sender_address": "#apply_address",
        "sender_country": "#product_country",
        "sender_contact": "#apply_contast",
        "sender_phone": "#apply_tel",
        "producer": "#s_apply_name",
        "producer_address": "#s_apply_address",
        "producer_country": "",
        "producer_contact": "#s_apply_contast",
        "producer_phone": "#s_apply_tel",
        "lab": "#checkJYJG_00000001",
        "test_requirement": "#addJYJX_00000001",
        "formula": "",
        "remark": "#remark",
        "submitter": "#inspection_name",
        "accept_no": "",
        "apply_date": "#apply_date",
    },
}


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
    # 登录门禁：正式业务流程开始前，先打开统一登录页等待人工登录，
    # 检测到跳转到目标系统列表页后再放行；已有浏览器/已登录则直接复用。
    login_gate_enabled: bool = True
    login_url: str = (
        "https://zwfw.nmpa.gov.cn/web/user/login?backUrl="
        "https://zwfw.nmpa.gov.cn/web/ssologin/HZPZCBAJYXXGLXT?returnUrl="
        "/itownet/_framework/main_index.jsp?log=first"
    )
    # 已登录目标页的 URL 特征（命中即视为登录成功、可进入业务流程）。
    logged_in_url_marker: str = "hzpEnterpriseApplylist.jsp"
    # 等待人工登录的超时秒数；超时后中止流程并提示。
    login_wait_timeout_s: int = 600
    # —— 复刻旧机器人客户端验证成功的 3.1/3.2 口径 ——
    # SSO 入口（旧 OpenWTSystem）：zwfw 登录态有效时访问它会自动 302 进 jyxt。
    sso_entry_url: str = (
        "https://zwfw.nmpa.gov.cn/web/ssologin/HZPZCBAJYXXGLXT"
        "?returnUrl=/itownet/_framework/main_index.jsp?log=first"
    )
    # 登录门户主机与“未登录表单”标志（旧 CheckLogin_zwfw 用 #username-2）。
    portal_host: str = "zwfw.nmpa.gov.cn"
    portal_login_form_selector: str = "#username-2"
    # 委托业务系统主机；到达该主机且不是 newlogin/login 页即视为 SSO 成功。
    jyxt_host: str = "jyxt.nmpa.gov.cn"
    jyxt_login_path_markers: list[str] = field(
        default_factory=lambda: ["newlogin", "/login", "login.jsp"]
    )
    # 3.2 changeMenu：菜单树 iframe、两级菜单文本、内容 iframe 与就绪搜索框。
    menu_iframe_marker: str = "show_menu_tree.jsp"
    menu_parent_text: str = "企业业务办理"
    menu_item_text: str = "化妆品检验"
    main_iframe_id: str = "mainframe"
    main_ready_selector: str = "#cname"
    # 是否启用旧项目 changeMenu 菜单流程；false 时回退到 system_link 旧逻辑。
    legacy_menu_flow: bool = True
    menu_max_rounds: int = 8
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

    @classmethod
    def builtin_default(cls) -> "SiteConfig":
        """内置默认配置：化妆品注册和备案检验信息管理系统（原 jyxt_preset.json）。

        每次调用都返回一份深拷贝，避免多个任务/界面实例互相改到同一份数据。
        """
        payload = copy.deepcopy(_BUILTIN_JYXT_PRESET)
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

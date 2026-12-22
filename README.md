# RPA脚本

本版把 `单机版委托单机器人` 的 Excel 数据层，与 Playwright 网页操作层整合到一个 PyQt6 程序里。

## 边界说明

- **目标是真实政务网站**（化妆品注册和备案检验信息管理系统），不连接本地演示站点。
- 内置配置里只有真实政务域名，没有账号、验证码识别或弹窗绕过逻辑。
- 登录由人工完成；正式业务流程开始前会先经过登录门禁：已停留在检验申请列表页则直接复用；未登录则打开统一登录页等待人工登录，检测到跳转目标列表页后才继续。
- 如果要用自定义站点，必须是你有明确授权的非生产测试系统，并由你提供地址、登录态标记、frame 作用域和字段选择器。
- 程序只连接已打开的 Chrome（通过 CDP），不自动启动浏览器。

## 功能

- PyQt6 界面里可以切换/编辑站点配置：基础地址、起始地址、预期主机名、iframe 标记、登录态选择器、字段选择器映射。CDP 地址默认自动处理，无需用户填写。
- 数据源为用户选择的 Excel，格式沿用 `单机版委托单机器人`：
  - `主表`
  - `OEM_生产信息`
  - `配方`
  - `检验项目`
  - `附件`
- 支持 iframe / frame 作用域：`frames` 可配置多级嵌套，`default_frame` 和 `selector_frames` 决定每个 selector 在哪个 frame 中执行。
- 运行前和执行中执行只读预检：主机是否匹配、iframe 是否存在、登录态标记是否可见。
- 查询后执行 `waitTableLoading` 等价逻辑：等 `loading_selector` 隐藏、等 `total_count_selector` 返回有效数量。
- 完整流程：
  1. 进入菜单 iframe，点击“化妆品检验”切到 `mainframe`
  2. 按样品中文名称查询
  3. 若有“继续申请”则点击，否则点击“化妆品检验申请”
  4. 在 `mainframe` 里填表
  5. 生成产品使用说明书 PDF
  6. 生成配方 Excel，打开 `winbox_frame` 并导入
  7. 在弹窗里执行 `addJYXMRow`、`addJYJX`、检验项目输入、`chooseBtn`
  8. 等 `submit_ready_selector`，点击 `btnExSubmit`，等 `submit_done_selector`
  9. 点“导出申请表”，等“确定导出信息吗？”弹窗并确认
  10. 保存表单样式的 `.xlsx` 导出文件
- 底部按钮仍是“返回主页 / 导出申请表 / 撤回流程”；`btnExSubmit` 是表单内的流程动作按钮，不是底部按钮。
- 流程结束后**不会关闭浏览器**：浏览器保持前台，多个任务复用同一个会话；需要关闭时由用户手动关闭浏览器窗口。
- 每一步截图到 `screenshots/`，日志和结果到 `output/`。
- 可打包成 exe。

## 安装

```bat
pip install -r requirements.txt
```

其中 `reportlab` 用于生成产品使用说明书 PDF，`openpyxl` 用于生成配方 Excel 和表单样式导出。

## 运行

```bat
run.bat
```

界面默认加载 `config/jyxt_preset.json`，连接你已打开的 Chrome 并执行。界面上有两个拖拽接收区：上方是委托数据 Excel 区（拖到窗口任意位置都会被识别，也可以点击接收区选择文件），下方青绿色的是【配方表】接收区（支持 `.xls` / `.xlsx` / `.xlsm`，点击选择文件也可以）。勾选要执行的产品后点击“运行完整流程”，勾选几个产品，就执行几次完整流程；运行过程中更换 Excel 或配方表会被拦截，待流程结束后再更换。

可识别的委托数据源（新旧格式 `.xls` / `.xlsx` / `.xlsm` 均支持）：`委托数据导入模板.xlsx`（批量下单，一行一个产品）、`药监委托单`（单张委托）、旧版五表数据源（`主表`、`OEM_生产信息`、`配方`、`检验项目`、`附件`）。把「配方表」拖到委托数据区也会自动识别并转交到配方区，不会当作任务数据报错；拖入其他无法识别的 Excel 仍会弹窗说明原因并保留当前已加载的数据，不会崩溃或清空任务列表。

配方表按站点要求“一个 sheet 一个配方”解析：sheet 名 = 配方名称，表头需包含 `标准中文名称`、`INCI名称`、`原料含量(%)`、`原料中成分含量(%)`、`实际成分含量(%)`、`使用目的`（`主要使用目的(必填)` 亦可）、`备注` 等列。识别成功后配方区会显示配方数量、配方名与原料条数，并把解析结果另存到 `output/formula_json/`。运行时执行到“填写申请表”步骤，程序会先点击【编辑配方】打开配方弹窗，按识别的配方逐个建立配方并填入原料行（标准中文名称 / INCI / 原料中成分含量 / 实际成分含量 / 备注 / 原料含量 / 使用目的），随后触发弹窗自带的保存，等弹窗关闭且“配方提交状态”回填为“已编辑”后继续后续步骤；未拖入配方表时会跳过【编辑配方】并在日志中提示。弹窗中已存在与配方表一致的配方时不会重复写入。

如果希望每一步先人工确认再继续，可以点击“分步运行”：首次点击执行第 1 步，之后按钮变为“下一步”，每点击一次只执行一个流程阶段（打开站点、进入模块、查询、打开申请表、填写、生成说明书、导入配方、检验项目与机构、提交、导出、读取结果），进度和日志会保留；“运行完整流程”仍保持原来的一次性连续执行效果。

运行完整流程、分步流程（含等待人工登录阶段）期间，“停止”按钮会亮起：点击后立即中断当前等待/点击/填表等操作，清空未执行的排队步骤并结束本轮流程，状态栏显示“已停止”；之后可重新点击“运行完整流程”或“分步运行”。

每次运行都会在 `output/<时间戳>/` 和 `screenshots/<时间戳>/` 下按任务分目录保存结果和截图，不会互相覆盖，并额外生成 `summary.json`。

如果要换站点：

1. 复制 `config/custom_template.json` 为 `config/my_site.json`。
2. 在界面“站点配置”里选择“自定义授权配置”，浏览选中 `my_site.json`。
3. 填入授权测试地址、预期主机名、iframe 标记、登录态选择器、`frames`、`selector_frames` 和各字段选择器。CDP 地址不用填，默认自动处理。
4. 点击“预检当前配置”确认无误，再运行。

## 登录门禁

门禁复刻旧机器人客户端 `Script_CheckOperatingEnvironment` / `GCMS.CheckLogin_zwfw` 与 `Script_OpenWTSystem` 的成功口径，判定与动作顺序：

1. 已有标签进入委托系统（`jyxt.nmpa.gov.cn` 且不是 `newlogin/login` 页），或命中列表页特征 `logged_in_url_marker`（默认 `hzpEnterpriseApplylist.jsp`）→ 直接复用，不重复导航。
2. 停在 zwfw 门户且仍有账号/验证码表单（`portal_login_form_selector`，默认 `#username-2`）→ 等待人工登录，不刷新、不自动填密，避免打断输入。
3. zwfw 已登录（出现 `#curr_corp_id` 企业信息或“注销”，或已离开登录表单）→ 程序主动导航 SSO 入口 `sso_entry_url`（旧 `OpenWTSystem` 地址），自动 302 进入 jyxt；SSO 中转跳转中不重复导航。
4. 落到 jyxt 的 `newlogin.jsp` 等会话失败页 → 节流重走 SSO。
5. 已有 Chrome 进程但未开调试通道 → 不强行多开，等待授权/提示；检测不到 Chrome 进程 → 自动拉起独立调试浏览器并打开 `login_url`。超时 `login_wait_timeout_s`（默认 600 秒）。

门禁的页面探测只做只读 `Runtime.evaluate` 与必要的 `Page.navigate`，不使用 Playwright、不注入自动化 init script，避免瑞数 WAF 拦截。配置项：

```json
{
  "login_gate_enabled": true,
  "login_url": "https://zwfw.nmpa.gov.cn/web/user/login?backUrl=...",
  "logged_in_url_marker": "hzpEnterpriseApplylist.jsp",
  "login_wait_timeout_s": 600,
  "sso_entry_url": "https://zwfw.nmpa.gov.cn/web/ssologin/HZPZCBAJYXXGLXT?returnUrl=/itownet/_framework/main_index.jsp?log=first",
  "portal_host": "zwfw.nmpa.gov.cn",
  "portal_login_form_selector": "#username-2",
  "jyxt_host": "jyxt.nmpa.gov.cn",
  "jyxt_login_path_markers": ["newlogin", "/login", "login.jsp"]
}
```

`login_gate_enabled` 置为 `false` 可关闭门禁，回到“假定浏览器已登录”的旧行为。

### 进入菜单（changeMenu）

进入系统后，步骤 1/2 复刻旧 `Script_OpenWTSystem` + `changeMenu`：已在 jyxt 框架内时不重复刷新；随后进入 `src` 含 `show_menu_tree.jsp` 的菜单 iframe，点击“企业业务办理 → 化妆品检验”，回到 `mainframe` 并等待列表搜索框 `#cname` 就绪；未就绪会按 `menu_max_rounds` 重试（子菜单已可见时不重复点父级，避免把菜单折叠）。相关配置：

```json
{
  "legacy_menu_flow": true,
  "menu_iframe_marker": "show_menu_tree.jsp",
  "menu_parent_text": "企业业务办理",
  "menu_item_text": "化妆品检验",
  "main_iframe_id": "mainframe",
  "main_ready_selector": "#cname",
  "menu_max_rounds": 8
}
```

`legacy_menu_flow` 置为 `false` 时回退到旧的 `selectors.system_link` 点击逻辑。若实际菜单文本或 iframe 地址与旧版不同，按登录后页面实际 DOM 修改上述字段即可。

连接恢复策略：门禁会忽略 Chrome 退出后残留的 `DevToolsActivePort` 死端口文件；连接被拒绝（WinError 10061）时自动重试并在无 Chrome 进程时重新拉起浏览器。若 Chrome 正在运行但未开启远程调试，会等待约 15 秒（同时自动处理“允许远程调试”弹窗），仍不可用则提示在 `chrome://inspect/#remote-debugging` 开启开关，或完全关闭 Chrome 后重跑由程序自动启动独立调试实例，不会强行多开窗口。

## CDP 连接与浏览器

程序默认连接你已打开的 Chrome（通过 DevToolsActivePort 自动发现）；仅在检测不到 Chromium 进程且门禁开启时，才自动启动带调试端口的浏览器。

- **自动启动固定使用 Google Chrome**：`browser_channel` 默认 `chrome`，此时只识别 `chrome.exe`，支持用户级安装路径（如 `%LOCALAPPDATA%\Google\Chrome\Bin\chrome.exe`）与注册表 App Paths；不会因为本机开着 Edge 而去匹配 Edge 窗口、复用 Edge 调试端口或回退启动 Edge。找不到 Chrome 会明确报错，而不是偷偷用 Edge 顶替。
- 程序通过 `%LOCALAPPDATA%\Google\Chrome\User Data\DevToolsActivePort` 读取日常 Chrome 的 WebSocket 地址。
- Chrome 首次收到 CDP 连接时会弹出授权确认，程序会自动点击“允许”。
- 任务结束或程序重连时只断开 Playwright/CDP，不关闭用户的 Chrome 和原有标签。

相关配置：

```json
{
  "browser_attach_mode": "auto",
  "browser_channel": "chrome",
  "browser_user_data_dir": "",
  "cdp_connect_timeout_ms": 90000
}
```

`browser_attach_mode` 支持：

- `auto`（默认）：优先尝试日常 Chrome 实时通道；
- `live`：只连接用户当前打开的 Chrome 实时调试通道；
- `classic`：扫描固定 CDP 端口并在必要时启动独立调试浏览器。

## 长时间运行与会话自动恢复

程序面向“浏览器和申报页面长期开着”的使用场景：每次预检或运行前都会检查已缓存的 CDP 会话是否仍可用。如果 Chrome 重启、调试开关变化或标签页被关闭，程序会自动重建连接并按需重新选页/新建目标页，无需重启软件。

- 每次任务前检测到失效会话会自动重连一次；重连不会关闭用户的浏览器窗口。
- Chrome 弹出“要允许远程调试吗？”授权窗口时，程序会自动识别并把该窗口置于前台；请用鼠标点击“允许”（默认选中“取消”，不要直接按回车）。弹窗关闭后日志会立即提示“正在确认连接结果”，无需重复点击按钮。
- 如果流程已经点击“提交”后连接中断，程序**不会**自动重跑流程，以免重复提交，并会提示先人工确认申请状态。
- 界面底部显示浏览器连接状态；点击“重新连接浏览器”时若当前会话健康会直接复用、不重复要求授权，只有连接确实断开才会重建并重新弹授权。
- 如果已打开页面就是配置的起始 URL，流程会直接复用而不强制刷新；页面被单独关闭时会在同一浏览器中新建标签页。

Chrome 的每次新 CDP 客户端连接都可能要求重新授权；桌面程序保持运行并复用会话时，多个委托单不会重复连接。若需要程序重启后也不重复点击允许，需要额外引入带 token 的本地常驻 CDP 桥，当前版本未内置该高权限组件。

## 预检条件

- `expected_host`：当前页面 hostname 必须完全一致。
- `iframe_marker`：页面中必须存在 `src` 包含该字符串的 iframe；留空则跳过。
- `logged_in_selector`：该选择器必须存在且可见；留空则跳过。

这些检查是只读的，不会点击或提交任何东西。

## frame 配置

`frames` 的 value 是一串 CSS selector，表示从顶层页面开始逐层进入的 iframe，例如：

```json
"frames": {
  "menu": ["iframe#menuFrame"],
  "main": ["iframe#mainframe"],
  "dialog": ["iframe#mainframe", "iframe#winbox_frame"]
}
```

`default_frame` 是默认作用域，`selector_frames` 可以给单个 selector 指定作用域。

## 导出申请表配置

站点配置 JSON 的 `selectors` 里：

- `export_button`：导出申请表按钮选择器
- `export_dialog`：确认弹窗选择器（例如“确定导出信息吗？”）
- `export_confirm`：弹窗里的“确认”按钮选择器

三个都填写时，流程会在提交成功后自动点导出、等待弹窗、点确认，并把下载的 `.xlsx` 文件保存到该任务输出目录下的 `导出文件/`。留空则跳过导出。

## 生成的附件与业务动作

每个任务输出目录下会生成：

```text
说明书.pdf
导出文件/委托申请表.xlsx
```

## 打包

```bat
pip install pyinstaller
build.bat
```

生成 `dist/RPA脚本.exe`。同事电脑仍需执行：

```bat
python -m playwright install chromium
```

因为 Chromium 浏览器不会打进 exe。

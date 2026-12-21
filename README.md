# RPA脚本

本版把 `单机版委托单机器人` 的 Excel 数据层，与 Playwright 网页操作层整合到一个 PyQt6 程序里。

## 边界说明

- **目标是真实政务网站**（化妆品注册和备案检验信息管理系统），不连接本地演示站点。
- 内置配置里只有真实政务域名，没有账号、验证码识别或弹窗绕过逻辑。
- 登录由人工完成；程序默认浏览器已经登录并停留在目标模块。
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

界面默认加载 `config/jyxt_preset.json`，连接你已打开的 Chrome 并执行。选择 Excel 后勾选要执行的产品，点击“运行完整流程”。勾选几个产品，就执行几次完整流程。

如果希望每一步先人工确认再继续，可以点击“分步运行”：首次点击执行第 1 步，之后按钮变为“下一步”，每点击一次只执行一个流程阶段（打开站点、进入模块、查询、打开申请表、填写、生成说明书、导入配方、检验项目与机构、提交、导出、读取结果），进度和日志会保留；“运行完整流程”仍保持原来的一次性连续执行效果。

每次运行都会在 `output/<时间戳>/` 和 `screenshots/<时间戳>/` 下按任务分目录保存结果和截图，不会互相覆盖，并额外生成 `summary.json`。

如果要换站点：

1. 复制 `config/custom_template.json` 为 `config/my_site.json`。
2. 在界面“站点配置”里选择“自定义授权配置”，浏览选中 `my_site.json`。
3. 填入授权测试地址、预期主机名、iframe 标记、登录态选择器、`frames`、`selector_frames` 和各字段选择器。CDP 地址不用填，默认自动处理。
4. 点击“预检当前配置”确认无误，再运行。

## CDP 连接与浏览器

程序默认连接你已打开的 Chrome（通过 DevToolsActivePort 自动发现），不自动启动浏览器。

- 程序通过 `%LOCALAPPDATA%\Google\Chrome\User Data\DevToolsActivePort` 读取浏览器 WebSocket 地址。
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

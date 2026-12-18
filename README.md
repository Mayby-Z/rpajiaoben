# RPA脚本

本版把 `单机版委托单机器人` 的 Excel 数据层，与 `网页流程演示器` 的 Playwright 网页操作层整合到一个 PyQt6 程序里。

## 边界说明

- **默认目标是本地演示站点**，不连接任何真实政务网站。
- 内置配置里没有真实政务域名，也没有账号、验证码识别或弹窗绕过逻辑。
- 登录由人工完成；程序默认浏览器已经登录并停留在目标模块。
- 如果要用自定义站点，必须是你有明确授权的非生产测试系统，并由你提供地址、登录态标记、frame 作用域和字段选择器。
- 窗口标题/进程信息只用于轻量发现，不能直接操作 DOM；复用日常 Chrome 时使用 Chrome 官方远程调试通道或显式 CDP 地址。

## 功能

- PyQt6 界面里可以切换/编辑站点配置：基础地址、起始地址、预期主机名、iframe 标记、登录态选择器、字段选择器映射。CDP 地址默认自动处理，无需用户填写。
- 数据源为用户选择的 Excel，格式沿用 `单机版委托单机器人`：
  - `主表`
  - `OEM_生产信息`
  - `配方`
  - `检验项目`
  - `附件`
- 支持 iframe / frame 作用域：`frames` 可配置多级嵌套，`default_frame` 和 `selector_frames` 决定每个 selector 在哪个 frame 中执行。
- CDP 全自动：默认地址 `http://127.0.0.1:9222`，并自动探测常见本地调试端口（9222/9223/9229/9333）；找不到已开启 CDP 的浏览器时，会自动启动带 `--remote-debugging-port` 的 Chrome 并打开配置站点，无需用户手动填写或敲命令。
- 运行前和执行中执行只读预检：主机是否匹配、iframe 是否存在、登录态标记是否可见。
- 查询后执行 `waitTableLoading` 等价逻辑：等 `loading_selector` 隐藏、等 `total_count_selector` 返回有效数量。
- 完整流程：
  1. 进入菜单 iframe，点击“化妆品检验”切到 `mainframe`
  2. 按样品中文名称查询
  3. 若有“继续申请”则点击，否则点击“化妆品检验申请”
  4. 在 `mainframe` 里填表
  5. 生成模拟产品说明书 PDF
  6. 生成模拟配方 Excel，打开 `winbox_frame` 并导入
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
python -m playwright install chromium
```

其中 `reportlab` 用于生成模拟说明书 PDF，`openpyxl` 用于生成模拟配方 Excel 和表单样式导出。

## 运行

```bat
run.bat
```

界面默认加载 `config/local_demo.json`。点击“启动本地演示站点”，再选择 Excel；界面会列出 `主表` 里的所有产品并默认全部勾选，你可以只勾选这次要执行的产品，再点“运行完整流程”。勾选几个产品，就执行几次完整流程。

如果希望每一步先人工确认再继续，可以点击“分步运行”：首次点击执行第 1 步，之后按钮变为“下一步”，每点击一次只执行一个流程阶段（打开站点、进入模块、查询、打开申请表、填写、生成说明书、导入配方、检验项目与机构、提交、导出、读取结果），进度和日志会保留；“运行完整流程”仍保持原来的一次性连续执行效果。

每次运行都会在 `output/<时间戳>/` 和 `screenshots/<时间戳>/` 下按任务分目录保存结果和截图，不会互相覆盖，并额外生成 `summary.json`。

如果要换站点：

1. 复制 `config/custom_template.json` 为 `config/my_site.json`。
2. 在界面“站点配置”里选择“自定义授权配置”，浏览选中 `my_site.json`。
3. 填入授权测试地址、预期主机名、iframe 标记、登录态选择器、`frames`、`selector_frames` 和各字段选择器。CDP 地址不用填，默认自动处理。
4. 点击“预检当前配置”确认无误，再运行。

## CDP 连接与浏览器自动启动

CDP 地址默认自动处理，用户不需要填写，也不需要手动敲 `--remote-debugging-port` 命令。

程序行为：

- **先做轻量窗口/进程检测**：统计浏览器进程数，枚举可见浏览器窗口标题，用 `expected_titles`、`expected_host`、`site.name` 判断用户是否已打开配置站点；这一步只读，不接管窗口句柄。
- **窗口标题命中优先**：标题匹配后，自动化优先在该浏览器实例里定位对应标签页；只有当前打开的浏览器没暴露可用调试通道时，才补开调试实例。
- **自动探测 CDP**：默认 `http://127.0.0.1:9222`，并尝试 `cdp_ports` 里的其他常见端口；地址会规范化为 `http://host:port`，自动去掉 `/list.html` 之类页面路径。若调试端口属于已匹配的同一实例，直接复用；若属于另一实例，也会作为兜底连接，不重复起浏览器。
- **找不到已开启 CDP 的浏览器时自动启动**：按 **Google Chrome → Microsoft Edge → 360安全浏览器 → 360极速浏览器 → Playwright Chromium** 的顺序找本机浏览器，优先用与已匹配窗口相同的真实浏览器二进制，而不是测试版 Chromium，带上：
  ```text
  --remote-debugging-port=<自动选择的端口>
  --user-data-dir=<固定配置目录，保留登录态>
  --no-first-run --no-default-browser-check
  ```
  并自动打开配置中的站点。
- 启动后等待 `/json/list` 返回匹配站点，再连接执行。
- 窗口枚举只用于只读判断用户是否真的打开了站点，不使用窗口句柄接管浏览器。

默认浏览器配置目录在：

```text
%LOCALAPPDATA%\RPA脚本\chrome-profile
```

可以用 `chrome_user_data_dir` 改成其他固定目录，这样自动启动的浏览器会保留登录状态。

## 复用当前日常 Chrome（Chrome 144+）

当 `browser_attach_mode` 为 `live` 时，程序不会启动独立 profile，而是连接用户当前打开的 Chrome：

1. 在日常 Chrome 打开 `chrome://inspect/#remote-debugging`。
2. 勾选 **Allow remote debugging for this browser instance**。
3. 运行程序；Chrome 首次收到 CDP 连接时会弹出授权确认，点击“允许”。
4. 程序在同一个默认浏览器上下文中查找目标标签；找不到时会新建自动化标签，不会把无关标签强制跳转到申报系统。
5. 任务结束或程序重连时只断开 Playwright/CDP，不关闭用户的 Chrome 和原有标签。

相关配置：

```json
{
  "browser_attach_mode": "live",
  "browser_channel": "chrome",
  "browser_user_data_dir": "",
  "cdp_connect_timeout_ms": 90000
}
```

`browser_user_data_dir` 留空时使用 `%LOCALAPPDATA%\Google\Chrome\User Data`。程序通过该目录下的 `DevToolsActivePort` 读取浏览器 WebSocket 地址；该模式不一定提供传统的 `/json/list` HTTP 接口。

`browser_attach_mode` 支持：

- `auto`（默认）：优先尝试日常 Chrome 实时通道，不可用时回退到 classic；
- `classic`：保留旧逻辑，扫描固定 CDP 端口并在必要时启动独立调试浏览器；
- `live`：只连接用户当前打开的 Chrome 实时调试通道，不自动启动独立浏览器。

## 长时间运行与会话自动恢复

程序面向“浏览器和申报页面长期开着”的使用场景：每次预检或运行前都会检查已缓存的 CDP 会话是否仍可用（包括一次真实的 `Browser.getVersion` 协议往返），并比对本次探测到的调试端点和浏览器实例 ID。如果 Chrome 重启、调试开关变化或标签页被关闭，程序会自动重建连接并按需重新选页/新建目标页，无需重启软件。

- 每次任务前检测到失效会话会自动重连一次；重连不会关闭用户的浏览器窗口。
- 日常 Chrome 的“新客户端连接授权”只在真的重建 CDP 连接时出现，定时健康检查只复用现有连接，不会反复弹窗。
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

`default_frame` 是默认作用域，`selector_frames` 可以给单个 selector 指定作用域，例如 `system_link` 在 `menu` 中，`formula_file_input` 在 `dialog` 中。

## 导出申请表配置

站点配置 JSON 的 `selectors` 里：

- `export_button`：导出申请表按钮选择器
- `export_dialog`：确认弹窗选择器（例如“确定导出信息吗？”）
- `export_confirm`：弹窗里的“确认”按钮选择器

三个都填写时，流程会在提交成功后自动点导出、等待弹窗、点确认，并把下载的 `.xlsx` 文件保存到该任务输出目录下的 `导出文件/`。留空则跳过导出。

导出的 `.xlsx` 是表单样式：合并单元格、标题行、样品名称/规格/数量/检验要求/送检单位/生产企业/备注等分区，并明确标注“本地演示导出文件，非真实申报材料”。

## 模拟附件与业务动作

每个任务输出目录下会生成：

```text
产品使用说明书_<产品名>_模拟.pdf
配方导入_<产品名>_模拟.xlsx
导出文件/委托申请表.xlsx
```

说明书 PDF 和配方 Excel 都明确标注为模拟文件；后续可以从别的数据源替换内容生成逻辑。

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

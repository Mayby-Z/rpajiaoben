# RPA脚本 项目长期约定

## 核心铁律：所有交互必须 isTrusted=true
- 目标站点（化妆品注册和备案检验信息管理系统 jyxt.nmpa.gov.cn）把一次性令牌绑定到**可信用户手势**。任何 `element.click()` / `dispatchEvent` / Playwright `locator.click()` 产生的 isTrusted=false 事件都会被服务端 400 拒绝（表现为请求失败、弹窗 iframe 空白、查询无结果）。
- **所有页面交互（点击为主）必须经 `src/realmouse.py` 的 `cdp_click_locator()`** 派发 CDP `Input.dispatchMouseEvent`，产生 isTrusted=true 的完整 mouse 序列。
- 严禁在 `src/automator.py` 里为点击添加任何"降级到普通点击"的兜底路径；可信点击失败应抛错中止，而不是静默改用非可信方式。
- 唯一点击收口点 = `WebAutomator._click_locator_real()`；`_click()` / `_click_real()` 及所有散点都走它。

## 坐标与 iframe（勿重复踩坑）
- 真实渲染坐标必须用 `getBoundingClientRect()`，不能用 Playwright `bounding_box()`（iframe 元素返回相对 frame 文档坐标，含滚动偏移）。
- 嵌套 iframe 需逐层累加 `window.frameElement.getBoundingClientRect()` 偏移到顶层视口。
- win32 `mouse_event`/`SendInput` 系统级鼠标点击对 Chrome **完全无效**（连 :hover 都不触发），不要用。

## 运行与打包
- 依赖在 `E:/python/python.exe`（默认 python 无 PyInstaller/playwright）。
- 用户实际运行的是打包后的 `dist/RPA脚本.exe`；**改完 src 必须重新运行 build.bat 里的 PyInstaller 命令重新打包**，否则改动不生效。
- CLI 分步模式：`RPA脚本.exe --step-until 5`；日志 `dist/output/cli_step_run.log`。

## 站点侧已知限制
- `selectjg_xm_jyjg_find.jsp`（检验项目弹窗）偶发 400 空白，属站点接口问题；流程里对弹窗失败做降级跳过，不让整步失败。
- 高频请求（短时间 6+ 次查询）触发临时风控；分步间 sleep 0.6s，调试时控制请求频率。

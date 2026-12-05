# CHANGELOG

## 2026.12.6

### 变更（界面重做）

- 侧边栏面板改为与 Home Assistant 一体的原生观感：自绘一条与 HA app bar 同规格（56px 高、`--app-header-background-color`、`--app-header-box-shadow`、20px/400 标题）的顶栏，左侧菜单按钮点击后派发 `hass-toggle-menu` 事件，交给 HA 打开侧边栏（与 HA 原生面板行为一致）。
- 去掉原来自绘的「云备份（七牛云）」独立标题行与刷新/清理文字按钮，改为顶栏右侧两个 40px 圆形图标按钮（刷新、清理临时文件），刷新时图标旋转。
- 列表由表格改为 HA 卡片 + 列表行：卡片使用 `--ha-card-*` 变量，单行「名称 + （时间 · 大小 · HA 版本 · 加密）」两行式排版，操作区为「选择还原」文字按钮 + 整包还原/删除图标按钮；窄屏自动换行。
- 内容区改为 `max-width: 1120px` 居中，不再铺满整屏；空状态、加载骨架、提示条、弹窗（HA dialog 风格：22px 标题、右上关闭、底部分隔操作栏）、文件树、还原目标输入框全部按 HA 控件规范重排。
- 全部配色/圆角/阴影走 HA 主题变量（`--primary-background-color`、`--card-background-color`、`--divider-color`、`--primary-color`、`--error-color`、`--warning-color`、`--ha-card-border-radius` 等），深色主题自动适配。
- 顶部实例信息行显示本实例前缀、UUID 前 8 位以及「N 份备份 · 共 X GB」统计。
- `panel.js` 已用 `node --check`（Node 22）通过语法校验。

### 说明

- 渲染方式核实（HA 2026.11.3）：`panel_custom.async_register_panel(module_url=...)` 的 `embed_iframe` 默认为 `False`，前端 `ha-panel-custom._createPanel()` 在 `!embed_iframe` 分支里直接 `document.createElement("<webcomponent_name>")` 并 append 到主窗口，**不走 iframe**；只有显式 `embed_iframe=True`（旧 js_url 模式）才包 iframe 并注入 `customPanelJS`。所以本面板是主窗口内的真 Web Component，主题变量与事件冒泡均与 HA 同域。
- 但 HA 的 `app-header` 是各内建面板（lovelace / config / history）自己渲染的，自定义面板不在该体系内，拿不到也借不到原生顶栏；因此采用「面板自绘同规格 app bar + 菜单按钮派发 `hass-toggle-menu`」的方案，视觉与交互对齐原生面板。
- 面板高度改为 `calc(100vh - safe-area-inset-top - safe-area-inset-bottom)`，避免 HA 给 `ha-panel-custom` 加安全区内边距后出现多余滚动条。
- 版本升至 2026.12.6。

## 2026.12.5

### 修复

- 修复备份代理从未注册成功的问题：`QiniuBackupAgent` 缺 `unique_id`，`BackupAgent.agent_id` 取属性时抛 `AttributeError`，异常发生在后台任务里被吞掉，表现为「集成正常、但 HA 备份页面里没有七牛云备份目标」。现用配置条目 `entry_id` 作为 `unique_id`。
- 修复升级后旧备份在列表中集体消失的问题：对象 key 不再包含 HA 版本号，统一为 `HomeAssistant/<UUID>/<YYYY-MM-DD>_<backup_id>.tar`；列表只列实例目录下这一层，旧布局（版本号子目录、`unknown` 目录）不参与列表 / 还原 / 删除，不做兼容。
- 修复实例 UUID 读取依赖进程工作目录的问题：改用 `hass.data["core.uuid"]`，兜底读 `hass.config.path(".storage/core.uuid")`，避免落到 `HomeAssistant/unknown/`。

### 变更

- `cloud_backup.create` 统一走 `upload_backup_with_meta`：上传 `.tar` 的同时写 `<key>.meta`，列表里的名称、时间、大小、HA 版本不再退化成占位值。
- 上传改为按 1 MB 分块、写盘放执行器线程，并回调 `on_progress(bytes_uploaded=...)`，不再阻塞事件循环。
- 由 `backup_id` 反查云端 key 改为精确匹配（只认 `YYYY-MM-DD_<backup_id>.tar`），不再用 `endswith` 模糊匹配，避免同名不同日期备份误撞。
- 云端找不到备份时抛标准 `BackupNotFound`，不再抛通用异常。
- 侧边栏面板顶部显示当前实例的对象前缀与 UUID 前 8 位，方便确认多实例隔离；新增 `/api/cloud_backup/info` 接口。
- `manifest.json` 版本升至 2026.12.5。
- 改动前源码备份：`_backup_2026-12-05/`（已加入 .gitignore）。

### 验证

- 在 HA 2026.11.3 + qiniu SDK 环境中真实导入组件：`import custom_components.cloud_backup.{backup,panel,qiniu}` 通过。
- 行为验证：`agent.agent_id == cloud_backup.entry123`；`prefix == HomeAssistant/<uuid>/`；`key_for()` 生成 `2026-12-05_<id>.tar`；`match_key()` 对新布局、缺元数据回退、找不到三类输入均返回预期结果；`is_current_key()` 排除版本号子目录与 `unknown` 目录。
- `python -m py_compile` 全模块语法检查通过；`panel.js` 已做括号/语法自查（本机无 node，未跑 `node --check`）。
- 未在真实七牛 bucket / 真实 HA 上跑端到端上传与还原，待在正式实例复核。

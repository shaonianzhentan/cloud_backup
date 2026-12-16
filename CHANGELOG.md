# CHANGELOG

## 2026.12.16

> 版本号规则：`年.月.日.当日序号`（4 段）。前三段取发版当天日期，末位是当天第几个版本，逐次 +1；次日重新从 1 开始。

### 2026.12.16.1 修复 cloud_backup.create 因本地备份代理为空而崩溃

- 现象：调用 `cloud_backup.create` 抛 `RuntimeError: coroutine raised StopIteration`，源头是 `__init__.py` 的 `next(iter(manager.local_backup_agents))`。
- 根因：`local_backup_agents` 只收 `LocalBackupAgent` 子类。HA OS / Supervised 下 `backup` 集成不注册本地代理（`backup/backup.py` 里 `is_hassio()` 为真时直接返回空列表），磁盘副本由 `hassio` 的 `SupervisorBackupAgent` 管理，而它只是普通 `BackupAgent`，于是该字典恒为空。只有 Core / Container 部署才有 `CoreLocalBackupAgent`。
- 新增 `backup.pick_local_agent(manager)`：先取 `local_backup_agents`，为空时回退到 `backup_agents` 里的 `backup` / `hassio` 代理，都没有返回 `None`。
- `_async_create_service` 改为两条路径：有可读磁盘文件（带 `get_backup_path` 的 `LocalBackupAgent`）时保持原逻辑（本地创建 → 读文件 → 上传 → 按 `delete` 删本地）；否则直接把七牛代理作为 `agent_ids`，由 HA 生成备份流交给本代理上传，不落本地文件，也不再假定存在本地路径。
- 代理尚未注册时抛出可读错误，而不是让 `BackupManager` 抛底层 `BackupManagerError`。
- `QiniuBackupAgent.async_delete_local` 同样改走 `pick_local_agent`，没有可用代理时只打 warning，不再 `StopIteration`。
- 改动前提交：`bb07ecf`。

## 2026.12.8

> 版本号规则：`年.月.日.当日序号`（4 段）。前三段取发版当天日期，末位是当天第几个版本，逐次 +1；次日重新从 1 开始。

### 2026.12.8.1 修复事件循环内读取 panel.js 的阻塞告警

- 修复 `panel.py` 在事件循环里 `Path.read_text()` 读取 `panel.js` 导致的 `Detected blocking call to read_text/open` 告警（HA 会为每次面板 JS 请求报一次）。
- 改为启动时在 executor 线程读一次，内容缓存在视图实例上；`GET /api/cloud_backup/panel.js` 直接返回内存字符串，不再触盘。
- 改动前提交：`d4021d5`。

## 2026.12.5

> 版本号规则：`年.月.日.当日序号`（4 段）。前三段取发版当天日期，末位是当天第几个版本，逐次 +1；次日重新从 1 开始。

### 2026.12.5.1 修复备份代理注册与对象路径布局

- 修复备份代理从未注册成功的问题：`QiniuBackupAgent` 缺 `unique_id`，`BackupAgent.agent_id` 取属性时抛 `AttributeError`，异常发生在后台任务里被吞掉，表现为「集成正常、但 HA 备份页面里没有七牛云备份目标」。现用配置条目 `entry_id` 作为 `unique_id`。
- 修复升级后旧备份在列表中集体消失的问题：对象 key 不再包含 HA 版本号，统一为 `HomeAssistant/<UUID>/<YYYY-MM-DD>_<backup_id>.tar`；列表只列实例目录下这一层，旧布局（版本号子目录、`unknown` 目录）不参与列表 / 还原 / 删除，不做兼容。
- 修复实例 UUID 读取依赖进程工作目录的问题：改用 `hass.data["core.uuid"]`，兜底读 `hass.config.path(".storage/core.uuid")`，避免落到 `HomeAssistant/unknown/`。
- `cloud_backup.create` 统一走 `upload_backup_with_meta`：上传 `.tar` 的同时写 `<key>.meta`，列表里的名称、时间、大小、HA 版本不再退化成占位值。
- 上传改为按 1 MB 分块、写盘放执行器线程，并回调 `on_progress(bytes_uploaded=...)`，不再阻塞事件循环。
- 由 `backup_id` 反查云端 key 改为精确匹配（只认 `YYYY-MM-DD_<backup_id>.tar`），不再用 `endswith` 模糊匹配，避免同名不同日期备份误撞。
- 云端找不到备份时抛标准 `BackupNotFound`，不再抛通用异常。
- 侧边栏面板顶部显示当前实例的对象前缀与 UUID 前 8 位，方便确认多实例隔离；新增 `/api/cloud_backup/info` 接口。
- 改动前源码备份：`_backup_2026-12-05/`（已加入 .gitignore）。

### 2026.12.5.2 面板界面重做为 HA 原生观感

- 侧边栏面板改为与 Home Assistant 一体的原生观感：自绘一条与 HA app bar 同规格（56px 高、`--app-header-background-color`、`--app-header-box-shadow`、20px/400 标题）的顶栏，左侧菜单按钮点击后派发 `hass-toggle-menu` 事件，交给 HA 打开侧边栏（与 HA 原生面板行为一致）。
- 去掉原来自绘的「云备份（七牛云）」独立标题行与刷新/清理文字按钮，改为顶栏右侧两个 40px 圆形图标按钮（刷新、清理临时文件），刷新时图标旋转。
- 列表由表格改为 HA 卡片 + 列表行：卡片使用 `--ha-card-*` 变量，单行「名称 + （时间 · 大小 · HA 版本 · 加密）」两行式排版，操作区为「选择还原」文字按钮 + 整包还原/删除图标按钮；窄屏自动换行。
- 内容区改为 `max-width: 1120px` 居中，不再铺满整屏；空状态、加载骨架、提示条、弹窗（HA dialog 风格：22px 标题、右上关闭、底部分隔操作栏）、文件树、还原目标输入框全部按 HA 控件规范重排。
- 全部配色/圆角/阴影走 HA 主题变量（`--primary-background-color`、`--card-background-color`、`--divider-color`、`--primary-color`、`--error-color`、`--warning-color`、`--ha-card-border-radius` 等），深色主题自动适配。
- 顶部实例信息行显示本实例前缀、UUID 前 8 位以及「N 份备份 · 共 X GB」统计。
- 渲染方式核实（HA 2026.11.3）：`panel_custom.async_register_panel(module_url=...)` 的 `embed_iframe` 默认为 `False`，前端 `ha-panel-custom._createPanel()` 在 `!embed_iframe` 分支里直接 `document.createElement("<webcomponent_name>")` 并 append 到主窗口，**不走 iframe**；只有显式 `embed_iframe=True`（旧 js_url 模式）才包 iframe 并注入 `customPanelJS`。所以本面板是主窗口内的真 Web Component，主题变量与事件冒泡均与 HA 同域。
- 但 HA 的 `app-header` 是各内建面板（lovelace / config / history）自己渲染的，自定义面板不在该体系内，拿不到也借不到原生顶栏；因此采用「面板自绘同规格 app bar + 菜单按钮派发 `hass-toggle-menu`」的方案，视觉与交互对齐原生面板。
- 面板高度改为 `calc(100vh - safe-area-inset-top - safe-area-inset-bottom)`，避免 HA 给 `ha-panel-custom` 加安全区内边距后出现多余滚动条。

### 2026.12.5.3 新增单个传感器实体

- 新增 `sensor.py`，只暴露一个实体 `sensor.cloud_backup`（显示名「云备份」，归属「七牛云备份」设备页，`DeviceEntryType.SERVICE`）：
  - 状态 = 最近一次备份的时间（`SensorDeviceClass.TIMESTAMP`），可直接用于自动化。
  - 属性 = 最近备份的名称/ID/大小/是否加密/HA 版本、`backup_count`、`total_size`(bytes)/`total_size_text`、`last_result`(成功/失败)/`last_result_message`/`last_result_at`、`instance_uuid`/`instance_prefix`/`bucket`/`ha_version`、`backups`（最近 20 条 `{name,date,backup_id,size,protected}`）、`scanned_at`。
- 数据用 `DataUpdateCoordinator` 每 15 分钟扫描一次本实例目录（`agent.async_list_backups()`），首次扫描失败不阻塞集成加载，后续自动重试。
- 新增 `runtime.py`：跨模块记录最近一次上传结果（`record_result`），并提供传感器的按需刷新回调；`backup.py` 的上传路径在成功/失败时各记一次，成功后立刻 `async_request_refresh()`，因此 HA 原生备份页或 `cloud_backup.create` 上传完成后传感器立即更新。
- `const.py` 的 `PLATFORMS` 由 `[]` 改为 `["sensor"]`；`__init__.py` 增加 `async_forward_entry_setups` / `async_unload_platforms`，卸载时一并卸载平台。
- README 增加「传感器（单个实体）」章节与「超过 48 小时未备份」自动化示例。

### 2026.12.5.4 移除选项流程，删除本地备份只由服务参数控制

- `config_flow.py` 删除 `async_get_options_flow` 与 `OptionsFlowHandler`，集成不再有「选项（Options）」流程：配置页只剩 Access Key / Secret Key / Bucket Name 三项，集成卡片上不再出现「配置」按钮。
- `const.py` 移除 `CONF_DELETE_LOCAL` 与 `DEFAULT_DELETE_LOCAL`。
- `backup.py` 移除 `self._delete_local` 与上传成功后的自动删除本地逻辑，`QiniuBackupAgent` 不再读取任何删除配置。
- `__init__.py` 的 `cloud_backup.create` 服务改为只看本次调用的 `delete` 参数（`bool(call.data.get("delete", False))`），默认保留本地备份；构造 agent 时直接传配置，不再强制覆盖 `delete_local`。
- `translations/en.json` 删除 `options` 段与 `config.step.init`；`services.yaml` 重写 `delete` 字段说明（只由本次调用决定，默认 false）。
- README 的「配置项：上传后删除本地备份」改为「关于『上传后删除本地备份』」，说明集成没有选项流程、删除只由服务参数控制；HA 原生备份页上传不会删除本地副本。

### 2026.12.5.5 更换品牌图标与 logo

- 重做 `brand/` 全套品牌图，替换原来的纯色蓝底云图标（边缘锯齿、造型扁平）：
  - 新标志 = 一个圆角描边的云朵轮廓 + 云内一个时钟圆盘，语义对应「云端定时备份 / 历史快照」，扁平几何风、粗细统一，蓝→青渐变（`#1E7CF2 → #18BCF2`）。
  - `icon.png`(256×256)、`icon@2x.png`(512×512)、`dark_icon.png`(256×256)、`dark_icon@2x.png`(512×512)，全部透明底、四周留白一致，24px 小尺寸仍可辨。
  - 新增横版 `logo.png`(512×200)、`logo@2x.png`(1024×400)、`dark_logo.png`(512×200)、`dark_logo@2x.png`(1024×400)：左侧标志 + 「云备份」中文标准字（微软雅黑 Bold），浅色版文字 `#12324D`、深色版文字 `#EAF7FF`。
- 侧边栏图标由 `mdi:cloud-upload-outline` 改为 `mdi:cloud-clock`，传感器实体图标改为同一枚 `mdi:cloud-clock`，与新标志语义一致（均为 HA 2026.11 前端已内置的 MDI 图标，已核对存在）。
- 旧品牌图备份到 `_backup_2026-12-05/brand_old/`（已被 .gitignore 忽略，仅本地）。

### 验证

- `python -m py_compile` 全模块通过；`translations/en.json` JSON 解析通过；`panel.js`（Node 22）`node --check` 通过。
- 在 HA 2026.11.3 + qiniu SDK 环境中真实导入组件：`import custom_components.cloud_backup.{backup,panel,qiniu,sensor,runtime,config_flow}` 通过。
- 行为验证：`agent.agent_id == cloud_backup.entry123`；`prefix == HomeAssistant/<uuid>/`；`key_for()` 生成 `2026-12-05_<id>.tar`；`match_key()` 对新布局、缺元数据回退、找不到三类输入均返回预期结果；`is_current_key()` 排除版本号子目录与 `unknown` 目录。
- 行为验证（传感器）：有备份时状态解析为 `2026-12-05 03:00:12+08:00`，`last_backup_name`/`backup_count`/`total_size_text`（386077134 → 368.2 MB）/`instance_prefix`/`scanned_at` 取值正确；无备份时状态为 `None`、`backup_count` 为 0。
- 行为验证（移除选项）：`const` 已无 `CONF_DELETE_LOCAL`，`config_flow` 无 `OptionsFlowHandler`（类上只保留 HA 基类自带的 `async_get_options_flow`，未覆写即不提供选项流），`QiniuBackupAgent` 无 `_delete_local` 属性，`CREATE_SCHEMA` 只含 `delete`。
- 未在真实七牛 bucket / 真实 HA 上跑端到端（备份代理出现在备份页、`cloud_backup.create` 落点、传/不传 `delete` 的本地文件行为、实体注册与刷新时机），待在正式实例复核。

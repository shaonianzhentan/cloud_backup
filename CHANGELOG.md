# CHANGELOG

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

# cloud_backup

在 Home Assistant 里把备份传到七牛云。

[![hacs_badge](https://img.shields.io/badge/Home-Assistant-%23049cdb)](https://www.home-assistant.io/)
[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

## 安装

HACS 添加本仓库 → 安装 → 重启 HA → 集成里搜索 `cloud_backup` → 填七牛云 AK / SK / 存储桶。

要求 Home Assistant 2025.1 及以上。

## 自动备份

```yaml
alias: 自动备份
trigger:
  - platform: time
    at: "03:00:00"
action:
  - service: cloud_backup.create
    data:
      delete: true   # 上传后删掉本地备份，默认 false 保留
```

备份存到 `HomeAssistant/<实例 core.uuid>/`，多套 HA 各有目录，互不干扰。

## 侧边栏「云备份」

仅管理员可见：

- **列表**：名称、时间、大小、HA 版本、是否加密
- **选择还原**：把备份下载到系统临时目录，按 `/config` 文件树勾选文件或整个目录还原，同名覆盖；加密备份只能用整包还原
- **整包还原**：走 HA 原生还原流程，完成后 HA 自动重启
- **删除** / **清理临时文件**

## 实体

`sensor.cloud_backup`：状态是最近一次备份时间，属性含 `last_backup_*`、`backup_count`、`total_size*`、`last_result*`、`instance_*`、`backups`（最近 20 条）。每 15 分钟扫描一次云端。

## 如果这个项目对你有帮助，请我喝杯<del style="font-size: 14px;">咖啡</del>奶茶吧😘
|  |支付宝|微信|
|---|---|---|
奶茶= | <img src="https://ha.jiluxinqing.com/img/alipay.png" align="left" height="160" width="160" alt="支付宝" title="支付宝">  |  <img src="https://ha.jiluxinqing.com/img/wechat.png" height="160" width="160" alt="微信支付" title="微信">

## 关注我的微信订阅号，了解更多HomeAssistant相关知识
<img src="https://ha.jiluxinqing.com/img/wechat-channel.png" height="160" alt="HomeAssistant家庭助理" title="HomeAssistant家庭助理">

---
**在使用的过程之中，如果遇到无法解决的问题，付费咨询请加Q`635147515`**

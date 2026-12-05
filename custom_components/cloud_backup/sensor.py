"""云备份传感器：一个实体汇总云备份状态，其余数据以属性形式暴露。

实体 `sensor.cloud_backup`：
- 状态 = 最近一次备份的时间（timestamp 设备类，可直接用于自动化/仪表盘）
- 属性 = 备份名称/大小/ID、备份份数、云端总占用、实例前缀与 UUID、bucket、
  HA 版本、最近一次上传结果（成功/失败/消息/时间）、最近备份清单、扫描时间

数据每 15 分钟扫描一次七牛云；`cloud_backup.create` 上传完成后会按需刷新。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .backup import QiniuBackupAgent
from .const import AGENT_NAME, DOMAIN
from .manifest import manifest
from .runtime import get_last_result, set_refresh_callback

LOGGER = logging.getLogger(__package__)

# 云端对象枚举有成本，15 分钟一次足够
SCAN_INTERVAL = timedelta(minutes=15)

# 属性里最多带多少条最近备份
MAX_BACKUP_ATTRIBUTES = 20


def _human_size(size: int | None) -> str:
    """把字节数转成易读字符串。"""
    if not size:
        return "0 B"
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    if size < 1024 * 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{size / (1024 * 1024 * 1024):.2f} GB"


def _parse_date(value: Any) -> datetime | None:
    """解析 AgentBackup.date（HA 里是 ISO 字符串，缺失时为 "unknown"）。"""
    if not value or not isinstance(value, str):
        return None
    return dt_util.parse_datetime(value)


class CloudBackupCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """扫描本实例目录下的云备份。"""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            LOGGER,
            name=f"{DOMAIN}_scan",
            update_interval=SCAN_INTERVAL,
        )
        self.entry = entry
        self.agent = QiniuBackupAgent(
            hass, {**entry.data, **entry.options}, entry.entry_id
        )

    async def _async_update_data(self) -> dict[str, Any]:
        """从七牛云拉取本实例的备份清单。"""
        try:
            backups = await self.agent.async_list_backups()
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"读取云端备份失败：{err}") from err

        backups.sort(key=lambda item: item.date or "", reverse=True)
        latest = backups[0] if backups else None
        return {
            "backups": backups,
            "latest": latest,
            "count": len(backups),
            "total_size": sum(item.size or 0 for item in backups),
            "scanned_at": dt_util.utcnow().isoformat(),
        }


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """创建云备份传感器。"""
    coordinator = CloudBackupCoordinator(hass, entry)
    # 首次扫描失败不阻塞集成加载：实体暂时不可用，后续自动重试
    await coordinator.async_refresh()

    set_refresh_callback(hass, coordinator.async_request_refresh)
    entry.async_on_unload(lambda: set_refresh_callback(hass, None))

    async_add_entities([CloudBackupSensor(coordinator, entry)])


class CloudBackupSensor(CoordinatorEntity[dict[str, Any]], SensorEntity):
    """云备份状态（单一实体，细节走属性）。"""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:cloud-upload-outline"
    _attr_name = "云备份"
    _attr_should_poll = False

    def __init__(
        self, coordinator: CloudBackupCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_cloud_backup"
        # 显示名用中文，实体 id 固定为英文，方便在 YAML/自动化里手写
        self.entity_id = "sensor.cloud_backup"

    @property
    def device_info(self) -> DeviceInfo:
        """把实体挂到一个「云备份」服务设备下。"""
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.entry_id)},
            name=AGENT_NAME,
            manufacturer="Qiniu",
            model="七牛云对象存储备份",
            entry_type=DeviceEntryType.SERVICE,
            sw_version=manifest.version,
        )

    @property
    def native_value(self) -> datetime | None:
        """最近一次备份的时间。"""
        data = self.coordinator.data or {}
        latest = data.get("latest")
        if latest is None:
            return None
        return _parse_date(latest.date)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """备份细节全部作为属性暴露。"""
        data = self.coordinator.data or {}
        latest = data.get("latest")
        agent: QiniuBackupAgent = self.coordinator.agent
        result = get_last_result(self.hass)

        backups = data.get("backups") or []
        recent = [
            {
                "name": item.name,
                "date": item.date,
                "backup_id": item.backup_id,
                "size": item.size,
                "protected": item.protected,
            }
            for item in backups[:MAX_BACKUP_ATTRIBUTES]
        ]

        if result is None:
            last_result = None
        else:
            last_result = "成功" if result.get("ok") else "失败"

        attributes: dict[str, Any] = {
            # 备份本身
            "last_backup_at": latest.date if latest else None,
            "last_backup_name": latest.name if latest else None,
            "last_backup_id": latest.backup_id if latest else None,
            "last_backup_size": latest.size if latest else None,
            "last_backup_size_text": _human_size(latest.size) if latest else None,
            "last_backup_protected": latest.protected if latest else None,
            "last_backup_ha_version": latest.homeassistant_version if latest else None,
            # 汇总
            "backup_count": data.get("count", 0),
            "total_size": data.get("total_size", 0),
            "total_size_text": _human_size(data.get("total_size")),
            # 上传结果
            "last_result": last_result,
            "last_result_message": result.get("message") if result else None,
            "last_result_at": result.get("at") if result else None,
            "last_result_backup_id": result.get("backup_id") if result else None,
            # 多实例隔离信息
            "instance_uuid": agent.qiniu.instance_uuid,
            "instance_prefix": agent.qiniu.prefix,
            "bucket": agent.qiniu.bucket_name,
            "ha_version": agent.qiniu.ha_version,
            # 清单与扫描时间
            "backups": recent,
            "scanned_at": data.get("scanned_at"),
        }
        return attributes

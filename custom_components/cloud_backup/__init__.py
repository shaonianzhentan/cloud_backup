"""cloud_backup：将 Home Assistant 系统备份上传到七牛云。"""

from __future__ import annotations

from contextlib import suppress

import voluptuous as vol

from homeassistant.components.backup import AgentBackup
from homeassistant.components.backup.const import DATA_MANAGER
from homeassistant.components.persistent_notification import async_create as pn_create
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .backup import QiniuBackupAgent, async_stream_file
from .const import (
    CONF_DELETE_LOCAL,
    DATA_BACKUP_AGENT_LISTENERS,
    DOMAIN,
    PLATFORMS,
)
from .panel import DATA_PANEL, async_setup_panel, async_unload_panel

# cloud_backup.create 服务：是否上传后删除本地备份
CREATE_SCHEMA = vol.Schema({vol.Optional("delete"): cv.boolean})


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """设置配置条目。"""
    # 确保监听列表存在，并通知 BackupManager 重新发现代理
    hass.data.setdefault(DATA_BACKUP_AGENT_LISTENERS, [])
    for listener in hass.data[DATA_BACKUP_AGENT_LISTENERS]:
        listener()

    if not hass.services.has_service(DOMAIN, "create"):
        hass.services.async_register(
            DOMAIN, "create", _async_create_service, schema=CREATE_SCHEMA
        )

    # 注册侧边栏「云备份」面板（仅注册一次）
    if DATA_PANEL not in hass.data:
        await async_setup_panel(hass)

    # 传感器平台（单实体：最近备份时间，其余数据走属性）
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """卸载配置条目。"""
    for listener in hass.data.get(DATA_BACKUP_AGENT_LISTENERS, []):
        listener()
    if hass.services.has_service(DOMAIN, "create"):
        hass.services.async_remove(DOMAIN, "create")
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    # 所有配置条目都已卸载时，移除侧边栏面板
    if not hass.config_entries.async_loaded_entries(DOMAIN):
        await async_unload_panel(hass)
    return unload_ok


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """配置更新后通知 BackupManager 刷新代理（删除本地等选项可能变化）。"""
    for listener in hass.data.get(DATA_BACKUP_AGENT_LISTENERS, []):
        listener()


def _fallback_meta(backup_id: str) -> AgentBackup:
    """本地元数据读不到时，构造一份最小可用的备份信息。"""
    return AgentBackup(
        addons=[],
        backup_id=backup_id,
        date="unknown",
        database_included=True,
        extra_metadata={},
        folders=[],
        homeassistant_included=True,
        homeassistant_version=None,
        name=backup_id,
        protected=False,
        size=0,
    )


async def _async_create_service(call) -> dict:
    """创建系统备份 → 上传到七牛云 → 按配置删除本地备份。

    流程：
    1. 通过 BackupManager 创建一个本地系统备份；
    2. 读取该备份的元数据，连同 .tar 一起上传到七牛云；
    3. 若服务参数 ``delete`` 或配置项 ``delete_local`` 为真，删除本地备份。
    """
    hass: HomeAssistant = call.hass
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise HomeAssistantError("cloud_backup 未配置")
    entry = entries[0]
    data = {**entry.data, **entry.options}

    delete_local = call.data.get("delete", data.get(CONF_DELETE_LOCAL, False))

    manager = hass.data.get(DATA_MANAGER)
    if manager is None:
        raise HomeAssistantError("备份组件不可用")

    local_agent_id = next(iter(manager.local_backup_agents))
    # 仅创建本地备份，上传由本服务自行完成，避免依赖代理注册时机
    new_backup = await manager.async_create_backup(
        agent_ids=[local_agent_id],
        include_addons=None,
        include_all_addons=False,
        include_database=True,
        include_folders=None,
        include_homeassistant=True,
        name=None,
        password=None,
    )
    slug = new_backup.backup_job_id

    local_agent = manager.local_backup_agents[local_agent_id]
    local_path = local_agent.get_backup_path(slug)
    meta: AgentBackup | None = None
    with suppress(Exception):
        meta = await local_agent.async_get_backup(slug)
    if meta is None:
        meta = _fallback_meta(slug)

    # 复制一份配置并关闭自动删本地，删不删由本次服务参数决定，避免重复删除
    agent = QiniuBackupAgent(
        hass, {**data, CONF_DELETE_LOCAL: False}, entry.entry_id
    )
    await agent.async_upload_backup(
        open_stream=lambda: async_stream_file(hass, local_path),
        backup=meta,
    )

    if delete_local:
        await agent.async_delete_local(slug)

    return {
        "backup_id": slug,
        "uploaded": True,
        "delete_local": delete_local,
        "key": agent.qiniu.key_for(slug, date=(meta.date or "")[:10] or None),
    }

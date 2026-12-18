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

from .backup import QiniuBackupAgent, async_stream_file, pick_local_agent
from .const import (
    DATA_BACKUP_AGENT_LISTENERS,
    DOMAIN,
    PLATFORMS,
)
from .panel import DATA_PANEL, async_setup_panel, async_unload_panel

# cloud_backup.create 服务：是否上传后删除本地备份（唯一入口，不做成全局配置）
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
    """配置更新后通知 BackupManager 刷新代理（如重新认证修改了凭据）。"""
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
    """创建系统备份 → 上传到七牛云 → 按服务参数决定是否删除本地备份。

    流程：
    1. 通过 BackupManager 创建备份。有磁盘备份代理（Core/Container）时先落本地，
       由本服务读取文件再上传；没有磁盘代理（HA OS/Supervised）时直接把七牛
       代理作为创建目标，由 HA 生成备份流交给本代理上传，不落本地文件。
    2. 读取该备份的元数据，连同 .tar 一起上传到七牛云。
    3. 仅当本次服务调用传入 ``delete: true`` 时删除本地备份
       （不在集成配置里做全局开关）。
    """
    hass: HomeAssistant = call.hass
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise HomeAssistantError("cloud_backup 未配置")
    entry = entries[0]
    data = {**entry.data, **entry.options}

    delete_local = bool(call.data.get("delete", False))

    manager = hass.data.get(DATA_MANAGER)
    if manager is None:
        raise HomeAssistantError("备份组件不可用")

    agent = QiniuBackupAgent(hass, data, entry.entry_id)
    local_agent = pick_local_agent(manager)

    # 只有真正的 LocalBackupAgent 才有 get_backup_path（HA OS 的 hassio 代理没有）
    has_local_file = local_agent is not None and hasattr(
        local_agent, "get_backup_path"
    )

    if not has_local_file:
        # 无磁盘备份代理：让 HA 直接写入七牛云，不需要本地中转文件
        if agent.agent_id not in manager.backup_agents:
            raise HomeAssistantError(
                "七牛云备份代理尚未在备份组件中注册，请稍后重试或重启 Home Assistant"
            )
        try:
            new_backup = await manager.async_create_backup(
                agent_ids=[agent.agent_id],
                include_addons=None,
                include_all_addons=False,
                include_database=True,
                include_folders=None,
                include_homeassistant=True,
                name=None,
                password=None,
            )
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(f"创建云备份失败：{err}") from err
        slug = new_backup.backup_job_id
        backup: AgentBackup | None = None
        with suppress(Exception):
            backup = await agent.async_get_backup(slug)
        key = (
            agent.qiniu.key_for_backup(backup)
            if backup is not None
            else agent.qiniu.key_for(slug)
        )
        return {
            "backup_id": slug,
            "uploaded": True,
            "delete_local": False,
            "key": key,
        }

    # 有磁盘代理：先创建本地备份，上传由本服务自行完成，避免依赖代理注册时机
    new_backup = await manager.async_create_backup(
        agent_ids=[local_agent.agent_id],
        include_addons=None,
        include_all_addons=False,
        include_database=True,
        include_folders=None,
        include_homeassistant=True,
        name=None,
        password=None,
    )
    slug = new_backup.backup_job_id

    local_path = local_agent.get_backup_path(slug)
    meta: AgentBackup | None = None
    with suppress(Exception):
        meta = await local_agent.async_get_backup(slug)
    if meta is None:
        meta = _fallback_meta(slug)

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
        "key": agent.qiniu.key_for_backup(meta),
    }

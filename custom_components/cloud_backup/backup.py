"""七牛云备份代理（Home Assistant 2025.1+ BackupAgent 接口）。"""

from __future__ import annotations

import inspect
import json
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from homeassistant.components.backup import (
    AgentBackup,
    BackupAgent,
    BackupNotFound,
)
from homeassistant.components.backup.const import DATA_MANAGER
from homeassistant.components.persistent_notification import (
    async_create as pn_create,
)
from homeassistant.core import HomeAssistant, callback

from .const import (
    AGENT_NAME,
    CONF_ACCESS_KEY,
    CONF_BUCKET_NAME,
    CONF_SECRET_KEY,
    DATA_BACKUP_AGENT_LISTENERS,
    DOMAIN,
)
from .qiniu import (
    Qiniu,
    date_from_key,
    is_current_key,
    match_key,
    strip_date_prefix,
)
from .runtime import record_result

LOGGER = logging.getLogger(__package__)

# 流式读写分块大小
_CHUNK_SIZE = 1024 * 1024


# 本机磁盘备份代理所属的集成域（Core 为 backup，HA OS 为 hassio）
LOCAL_AGENT_DOMAINS = ("backup", "hassio")


def pick_local_agent(manager: Any) -> BackupAgent | None:
    """返回本机磁盘上的备份代理，没有则返回 None。

    Core / Container 部署由 ``backup`` 集成提供 ``CoreLocalBackupAgent``；
    HA OS / Supervised 下 core 不注册本地代理（``local_backup_agents`` 为空），
    磁盘副本改由 Supervisor 的 ``hassio`` 代理管理。后者不是
    ``LocalBackupAgent``，没有 ``get_backup_path``，调用方需自行判断。
    """
    local_agents = getattr(manager, "local_backup_agents", None) or {}
    for agent in local_agents.values():
        return agent
    for agent in (getattr(manager, "backup_agents", None) or {}).values():
        if getattr(agent, "domain", "") in LOCAL_AGENT_DOMAINS:
            return agent
    return None


async def async_get_backup_agents(hass: HomeAssistant) -> list[BackupAgent]:
    """返回七牛云备份代理（仅在配置条目已加载时）。"""
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        LOGGER.debug("未加载 %s 的配置条目", DOMAIN)
        return []
    entry = entries[0]
    data = {**entry.data, **entry.options}
    return [QiniuBackupAgent(hass, data, entry.entry_id)]


@callback
def async_register_backup_agents_listener(
    hass: HomeAssistant,
    *,
    listener: Callable[[], None],
    **kwargs: Any,
) -> Callable[[], None]:
    """注册监听：当代理增删时通知 BackupManager 刷新。"""
    hass.data.setdefault(DATA_BACKUP_AGENT_LISTENERS, []).append(listener)

    @callback
    def remove_listener() -> None:
        """移除监听。"""
        hass.data[DATA_BACKUP_AGENT_LISTENERS].remove(listener)

    return remove_listener


async def async_stream_file(hass: HomeAssistant, path: Path) -> AsyncIterator[bytes]:
    """把本地文件按块读出为异步流。"""
    handle = await hass.async_add_executor_job(open, path, "rb")
    try:
        while True:
            chunk = await hass.async_add_executor_job(handle.read, _CHUNK_SIZE)
            if not chunk:
                break
            yield chunk
    finally:
        await hass.async_add_executor_job(handle.close)


class QiniuBackupAgent(BackupAgent):
    """七牛云备份代理。"""

    domain = DOMAIN
    name = AGENT_NAME

    def __init__(self, hass: HomeAssistant, data: dict[str, Any], unique_id: str) -> None:
        """初始化代理。

        ``unique_id`` 必须是稳定值（用配置条目 entry_id），
        BackupAgent.agent_id 依赖它拼接 ``domain.unique_id``。
        """
        super().__init__()
        self._hass = hass
        self.unique_id = unique_id
        # backup_id → 对象 key 缓存（新文件名不含 ID，定位靠读 .meta）
        self._key_cache: dict[str, str] = {}
        self._qiniu = Qiniu(
            hass,
            data[CONF_ACCESS_KEY],
            data[CONF_SECRET_KEY],
            data[CONF_BUCKET_NAME],
        )

    @property
    def qiniu(self) -> Qiniu:
        """暴露存储封装，供面板/服务复用。"""
        return self._qiniu

    async def async_upload_backup(
        self,
        *,
        open_stream: Callable[[], Coroutine[Any, Any, AsyncIterator[bytes]]],
        backup: AgentBackup,
        on_progress: Callable[..., None] | None = None,
        **kwargs: Any,
    ) -> None:
        """将备份流上传到七牛云。

        流程：把流按块写入临时文件（写盘放到执行器线程，不阻塞事件循环），
        再连同元数据一起上传；上传成功后按配置清理本地副本。
        """
        with NamedTemporaryFile(suffix=".tar", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        uploaded = 0
        try:
            handle = await self._hass.async_add_executor_job(open, tmp_path, "wb")
            try:
                # HA 传进来的 open_stream 是 async 函数（要 await 才拿到流），
                # 而本集成自己传的 async_stream_file 是异步生成器（直接就是流），
                # 两种都要能吃。
                stream = open_stream()
                if inspect.isawaitable(stream):
                    stream = await stream
                async for chunk in stream:
                    await self._hass.async_add_executor_job(handle.write, chunk)
                    uploaded += len(chunk)
                    if on_progress is not None:
                        on_progress(bytes_uploaded=uploaded)
            finally:
                await self._hass.async_add_executor_job(handle.close)

            key = self._qiniu.key_for_backup(backup)
            await self._hass.async_add_executor_job(
                self._qiniu.upload_backup_with_meta,
                str(tmp_path),
                backup.as_dict(),
                key,
            )
            self._key_cache[backup.backup_id] = key
        except Exception as err:  # noqa: BLE001
            # 记录失败，让传感器能反映最近一次上传结果
            record_result(self._hass, False, str(err), backup.backup_id)
            raise
        finally:
            with suppress(OSError):
                tmp_path.unlink()

        filename = key.rsplit("/", 1)[-1]
        record_result(
            self._hass, True, f"备份 {filename} 已上传到七牛云", backup.backup_id
        )

        pn_create(
            self._hass,
            f"备份 {filename} 已完成，文件已成功上传到七牛云。",
            title="云备份成功",
            notification_id=f"{DOMAIN}.{backup.backup_id}",
        )

    async def async_delete_local(self, backup_id: str) -> None:
        """仅删除本机备份副本，保留云端副本。"""
        try:
            manager = self._hass.data.get(DATA_MANAGER)
            if manager is None:
                return
            local_agent = pick_local_agent(manager)
            if local_agent is None:
                LOGGER.warning(
                    "没有可用的本地备份代理，跳过删除本地副本 (%s)", backup_id
                )
                return
            await local_agent.async_delete_backup(backup_id)
            with suppress(Exception):
                # 同步 BackupManager 的已知备份集合，避免 UI 残留
                manager.known_backups.remove(backup_id)
        except Exception as err:  # noqa: BLE001
            LOGGER.warning("删除本地备份失败 (%s): %s", backup_id, err)

    async def _resolve_key(self, backup_id: str) -> str | None:
        """由 backup_id 反查云端对象 key。

        新文件名（版本_日期_时分_秒微秒.tar）不含 ID，先按旧命名直接匹配，
        匹配不到再逐个读 .meta 比对 backup_id。
        """
        cached = self._key_cache.get(backup_id)
        if cached:
            return cached

        keys = await self._hass.async_add_executor_job(self._qiniu.list_keys)
        prefix = self._qiniu.prefix
        candidates = [key for key in keys if is_current_key(prefix, key)]

        quick = match_key(candidates, backup_id)
        if quick:
            self._key_cache[backup_id] = quick
            return quick

        for key in candidates:
            try:
                raw = await self._hass.async_add_executor_job(
                    self._qiniu.download_data, key + ".meta"
                )
                if json.loads(raw.decode("utf-8")).get("backup_id") == backup_id:
                    self._key_cache[backup_id] = key
                    return key
            except Exception as err:  # noqa: BLE001
                LOGGER.debug("读取元数据跳过 %s: %s", key, err)
        return None

    async def async_delete_backup(self, backup_id: str, **kwargs: Any) -> None:
        """从七牛云删除备份（同时删除元数据对象）。"""
        key = await self._resolve_key(backup_id)
        if key is None:
            raise BackupNotFound(f"云端未找到备份: {backup_id}")

        def _delete() -> None:
            self._qiniu.delete(key)
            with suppress(Exception):
                self._qiniu.delete(key + ".meta")

        await self._hass.async_add_executor_job(_delete)

    async def async_list_backups(self, **kwargs: Any) -> list[AgentBackup]:
        """列举本实例目录下的备份。"""
        objects = await self._hass.async_add_executor_job(
            self._qiniu.list_objects
        )
        prefix = self._qiniu.prefix
        backups: list[AgentBackup] = []
        for item in objects:
            # 旧布局（版本号子目录、unknown 目录）不再列出
            if not is_current_key(prefix, item["key"]):
                continue
            backup = await self._build_backup(item["key"], item["size"])
            self._key_cache[backup.backup_id] = item["key"]
            backups.append(backup)
        return backups

    def filename_for(self, backup_id: str) -> str | None:
        """返回备份在云端的实际文件名（给面板展示）。"""
        key = self._key_cache.get(backup_id)
        return key.rsplit("/", 1)[-1] if key else None

    async def async_get_backup(
        self, backup_id: str, **kwargs: Any
    ) -> AgentBackup:
        """根据 backup_id 返回单个备份。"""
        key = await self._resolve_key(backup_id)
        if key is None:
            raise BackupNotFound(f"云端未找到备份: {backup_id}")
        size = await self._hass.async_add_executor_job(self._qiniu.stat_size, key)
        return await self._build_backup(key, size)

    async def _build_backup(self, key: str, size: int = 0) -> AgentBackup:
        """由元数据对象构造 AgentBackup，缺失时回退为最小信息。

        回退时大小用对象列表里的实际 fsize、日期从 key 前缀解析，
        避免元数据读不到时整个列表显示 0 B / unknown。
        """
        try:
            raw = await self._hass.async_add_executor_job(
                self._qiniu.download_data, key + ".meta"
            )
            return AgentBackup.from_dict(json.loads(raw.decode("utf-8")))
        except Exception as err:  # noqa: BLE001
            LOGGER.warning("读取备份元数据失败，使用对象信息兜底 (%s): %s", key, err)
            base = key.rsplit("/", 1)[-1].removesuffix(".tar")
            return AgentBackup(
                addons=[],
                backup_id=base,
                date=date_from_key(key),
                database_included=False,
                extra_metadata={},
                folders=[],
                homeassistant_included=True,
                homeassistant_version=None,
                name=base,
                protected=False,
                size=size,
            )

    async def async_download_backup(
        self, backup_id: str, **kwargs: Any
    ) -> AsyncIterator[bytes]:
        """从七牛云下载备份并以字节流返回。"""
        key = await self._resolve_key(backup_id)
        if key is None:
            raise BackupNotFound(f"云端未找到备份: {backup_id}")
        with NamedTemporaryFile(suffix=".tar", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            await self._hass.async_add_executor_job(
                self._qiniu.download, key, str(tmp_path)
            )
            async for chunk in async_stream_file(self._hass, tmp_path):
                yield chunk
        finally:
            with suppress(OSError):
                tmp_path.unlink()

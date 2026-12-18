"""云备份侧边栏 JS 面板与还原接口。

面板为原生 Web Component（cloud_backup-panel，见 panel.js，无第三方依赖）：
- 通过 ``panel_custom.async_register_panel(module_url=...)`` 注册（HA 2026.11）；
- 接口使用 HA 标准鉴权（面板内通过 ``hass.fetchWithAuth`` 调用），仅管理员可用。

功能：备份列表 / 删除云备份 / 选择性还原（下载备份到临时目录 → 列出配置归档
文件树 → 勾选还原到 /config 内）/ 整包还原（调用 HA BackupManager）/ 清理临时文件。
"""

from __future__ import annotations

import json
import logging
import shutil
import tarfile
import tempfile
import urllib.request
from http import HTTPStatus
from pathlib import Path
from typing import Any

from aiohttp import web
from homeassistant.components import frontend, panel_custom
from homeassistant.components.backup.const import DATA_MANAGER
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

from .backup import QiniuBackupAgent
from .const import DOMAIN

LOGGER = logging.getLogger(__package__)

DATA_PANEL = f"{DOMAIN}_panel"

PANEL_JS_URL = "/api/cloud_backup/panel.js"

# 集成版本号，用于给模块 URL 加查询参数：每次发版 URL 都变，浏览器就不会吃旧缓存
VERSION = json.loads((Path(__file__).parent / "manifest.json").read_text("utf-8"))["version"]
MODULE_URL = f"{PANEL_JS_URL}?v={VERSION}"

# 临时目录名（挂在系统临时目录下，只放下载的备份包，不落在 /config 内）
TMP_DIR_NAME = "cloud_backup"

# 旧版本把下载包放在 /config 下，启动时清理一次，之后不再使用
LEGACY_TMP_DIR_NAME = ".cloud_backup_tmp"


def _tmp_dir() -> Path:
    """返回存放下载备份包的系统临时目录（如 /tmp/cloud_backup）。"""
    return Path(tempfile.gettempdir()) / TMP_DIR_NAME

# 顶层备份包中 Home Assistant 配置归档的文件名关键字
INNER_ARCHIVE_KEYWORD = "homeassistant"

# 内层归档里 /config 的挂载前缀：data/xxx 对应 /config/xxx
CONFIG_ROOT = "data/"

_CHUNK_SIZE = 1024 * 1024


def _get_agent(hass: HomeAssistant) -> QiniuBackupAgent:
    """从配置条目构造七牛云备份代理。

    不能用 ``async_loaded_entries``：面板是在 ``async_setup_entry`` 里注册的，
    那一刻条目仍处于 SETUP_IN_PROGRESS，加载完成后才算 loaded，
    启动后紧接着的请求会误判成「未配置」。
    """
    entries = hass.config_entries.async_entries(DOMAIN)
    if not entries:
        raise RuntimeError("cloud_backup 未配置")
    entry = entries[0]
    data = {**entry.data, **entry.options}
    return QiniuBackupAgent(hass, data, entry.entry_id)


def _tasks(hass: HomeAssistant) -> dict[str, dict]:
    """返回任务字典。"""
    return hass.data[DATA_PANEL]["tasks"]


def _new_task(
    hass: HomeAssistant, task_type: str, backup_id: str, message: str
) -> dict[str, Any]:
    """创建异步任务并登记。"""
    tasks = _tasks(hass)
    task: dict[str, Any] = {
        "id": f"task-{len(tasks) + 1}-{backup_id}",
        "type": task_type,
        "backup_id": backup_id,
        "status": "running",
        "message": message,
        "progress": 0,
        "result": None,
        "error": None,
        "tar_path": None,
        "tree": None,
        "protected": False,
    }
    tasks[task["id"]] = task
    return task


def _clean_member_name(name: str) -> str:
    """清洗归档成员路径：去掉 ./ 前缀与空段，丢弃 .. 段防止路径穿越。"""
    parts: list[str] = []
    for part in name.replace("\\", "/").split("/"):
        if part in ("", ".", ".."):
            continue
        parts.append(part)
    return "/".join(parts)


def _find_inner_member(outer: tarfile.TarFile) -> tarfile.TarInfo:
    """在顶层备份包中查找 Home Assistant 配置归档（homeassistant.tar.gz）。"""
    for member in outer.getmembers():
        if (
            member.isfile()
            and member.name.lower().endswith(".tar.gz")
            and INNER_ARCHIVE_KEYWORD in Path(member.name).name.lower()
        ):
            return member
    raise RuntimeError("备份中没有找到 Home Assistant 配置归档（homeassistant.tar.gz）")


def _build_tree(tar_path: str) -> list[dict[str, Any]]:
    """读取配置归档内的文件清单（不解压到磁盘，仅流式读取成员表）。"""
    tree: list[dict[str, Any]] = []
    with tarfile.open(tar_path, "r") as outer:
        inner_member = _find_inner_member(outer)
        fileobj = outer.extractfile(inner_member)
        if fileobj is None:
            raise RuntimeError("无法读取配置归档内容")
        with tarfile.open(fileobj=fileobj, mode="r:gz") as inner:
            for member in inner.getmembers():
                name = _clean_member_name(member.name)
                if not name:
                    continue
                tree.append(
                    {"name": name, "size": member.size, "is_dir": member.isdir()}
                )
    tree.sort(key=lambda item: item["name"])
    return tree


def _extract_files(tar_path: str, wanted: set[str], target_dir: str, task: dict) -> int:
    """从配置归档中按勾选抽取文件，写入目标目录。"""
    restored = 0
    with tarfile.open(tar_path, "r") as outer:
        inner_member = _find_inner_member(outer)
        fileobj = outer.extractfile(inner_member)
        if fileobj is None:
            raise RuntimeError("无法读取配置归档内容")
        with tarfile.open(fileobj=fileobj, mode="r:gz") as inner:
            members = [
                member
                for member in inner.getmembers()
                if member.isfile() and _clean_member_name(member.name) in wanted
            ]
            total = len(members)
            done = 0
            for member in members:
                name = _clean_member_name(member.name)
                if not name:
                    continue
                # 归档内层以 data/ 代表 /config，落盘前必须剥掉，否则会写到 /config/data 下
                rel = name[len(CONFIG_ROOT):] if name.startswith(CONFIG_ROOT) else name
                if not rel:
                    continue
                dest = Path(target_dir) / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = inner.extractfile(member)
                if src is None:
                    continue
                with open(dest, "wb") as fh:
                    shutil.copyfileobj(src, fh, _CHUNK_SIZE)
                done += 1
                restored += 1
                task["message"] = f"正在还原 {rel}"
                task["progress"] = int(done / total * 100) if total else 100
    return restored


def _download_with_progress(
    qiniu, key: str, path: str, task: dict[str, Any], total: int
) -> None:
    """流式下载备份并回写进度（在 executor 线程里执行）。"""
    url = qiniu._private_url(key)
    done = 0
    with urllib.request.urlopen(url, timeout=60) as resp, open(path, "wb") as fh:
        while True:
            chunk = resp.read(_CHUNK_SIZE)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            if total:
                task["progress"] = min(99, int(done * 100 / total))
                task["message"] = (
                    f"正在下载备份 {done / 1048576:.1f} MB / {total / 1048576:.1f} MB"
                )
            else:
                task["message"] = f"正在下载备份 {done / 1048576:.1f} MB"
    task["progress"] = 100


async def _async_prepare_backup(
    hass: HomeAssistant, task: dict[str, Any], backup_id: str
) -> None:
    """下载备份到临时目录并列出内容树。"""
    try:
        agent = _get_agent(hass)
        key = await agent._resolve_key(backup_id)
        if key is None:
            raise RuntimeError("云端未找到该备份")

        meta = await agent.async_get_backup(backup_id)
        if meta is not None and meta.protected:
            task["protected"] = True
            task["status"] = "done"
            task["progress"] = 100
            task["message"] = "该备份为加密备份，暂不支持选择性还原，请使用整包还原"
            return

        tmp_dir = _tmp_dir()
        # 同一时间只保留一份下载的备份；清空后必须重建目录，
        # 否则后续下载会因目录不存在直接 FileNotFoundError
        await hass.async_add_executor_job(shutil.rmtree, str(tmp_dir), True)
        await hass.async_add_executor_job(
            lambda: tmp_dir.mkdir(parents=True, exist_ok=True)
        )
        LOGGER.info("下载备份到临时目录: %s", tmp_dir)

        tar_path = tmp_dir / f"{backup_id}.tar"
        total = await hass.async_add_executor_job(agent._qiniu.stat_size, key)
        task["message"] = "正在从七牛云下载备份（请耐心等待）..."
        task["progress"] = 0
        await hass.async_add_executor_job(
            _download_with_progress, agent._qiniu, key, str(tar_path), task, total
        )
        task["tar_path"] = str(tar_path)

        task["message"] = "正在读取备份内容..."
        task["tree"] = await hass.async_add_executor_job(_build_tree, str(tar_path))
        task["progress"] = 100
        task["status"] = "done"
        task["message"] = "下载完成，请选择要还原的文件"
    except Exception as err:  # noqa: BLE001
        LOGGER.exception("读取备份内容失败")
        task["status"] = "error"
        task["error"] = str(err)


async def _async_restore_files(
    hass: HomeAssistant,
    task: dict[str, Any],
    backup_id: str,
    files: list[str],
) -> None:
    """按勾选还原文件到 /config（备份内层 data/ 对应 /config）。"""
    try:
        prepared = next(
            (
                item
                for item in _tasks(hass).values()
                if item["type"] == "prepare"
                and item["backup_id"] == backup_id
                and item.get("tar_path")
            ),
            None,
        )
        tar_path = prepared.get("tar_path") if prepared else None
        if not tar_path or not Path(tar_path).exists():
            raise RuntimeError("备份未下载或临时文件已清理，请重新点击「选择还原」")

        config_dir = Path(hass.config.config_dir).resolve()

        task["message"] = "准备还原文件..."
        count = await hass.async_add_executor_job(
            _extract_files, tar_path, set(files), str(config_dir), task
        )
        task["progress"] = 100
        task["status"] = "done"
        task["message"] = f"已还原 {count} 个文件到 {config_dir}"
        task["result"] = {"restored": count, "target": str(config_dir)}
    except Exception as err:  # noqa: BLE001
        LOGGER.exception("还原文件失败")
        task["status"] = "error"
        task["error"] = str(err)


def _find_agent_id(hass: HomeAssistant) -> str | None:
    """在 BackupManager 中找到本集成的备份代理 ID。"""
    manager = hass.data.get(DATA_MANAGER)
    if manager is None:
        return None
    try:
        for agent_id, agent in manager.backup_agents.items():
            if getattr(agent, "domain", None) == DOMAIN:
                return agent_id
    except AttributeError:
        pass
    return None


async def _async_restore_full(
    hass: HomeAssistant, backup_id: str, password: str | None
) -> None:
    """整包还原（调用 HA BackupManager，HA 会重启）。"""
    manager = hass.data.get(DATA_MANAGER)
    if manager is None:
        raise RuntimeError("备份组件不可用")
    agent_id = _find_agent_id(hass)
    if agent_id is None:
        raise RuntimeError("未找到七牛云备份代理")
    kwargs: dict[str, Any] = {
        "backup_id": backup_id,
        "agent_id": agent_id,
        "password": password,
        "restore_addons": None,
        "restore_database": True,
        "restore_folders": None,
        "restore_homeassistant": True,
    }
    hass.async_create_task(manager.async_restore_backup(**kwargs))


def _is_admin(hass: HomeAssistant, request: web.Request) -> bool:
    """仅管理员可调用还原相关接口。"""
    user = request.get("hass_user")
    return bool(user is not None and user.is_admin)


class _BaseView(HomeAssistantView):
    """接口基类：HA 标准鉴权 + 管理员校验 + JSON 解析。"""

    requires_auth = True

    def _deny(self, message: str, status: HTTPStatus) -> web.Response:
        return self.json_message(message, status)

    async def _json_body(self, request: web.Request) -> dict[str, Any]:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}


class CloudBackupPanelJSView(HomeAssistantView):
    """面板 JS 模块（前端启动时以 script 方式加载，无需鉴权，仅含 UI 代码）。"""

    url = PANEL_JS_URL
    name = "api:cloud_backup:panel_js"
    requires_auth = False

    def __init__(self, text: str) -> None:
        """缓存 panel.js 内容，避免在事件循环里读文件。"""
        self._text = text

    async def get(self, request: web.Request, **kwargs: Any) -> web.Response:
        """返回 panel.js。"""
        return web.Response(
            text=self._text,
            content_type="text/javascript",
            charset="utf-8",
            headers={"Cache-Control": "no-cache, must-revalidate"},
        )


class CloudBackupInfoView(_BaseView):
    """本实例的存储位置信息（用于面板顶部展示，确认多实例隔离）。"""

    url = "/api/cloud_backup/info"
    name = "api:cloud_backup:info"

    async def get(self, request: web.Request, **kwargs: Any) -> web.Response:
        """返回实例 UUID、对象前缀与 HA 版本。"""
        hass: HomeAssistant = request.app["hass"]
        if not _is_admin(hass, request):
            return self._deny("需要管理员权限", HTTPStatus.FORBIDDEN)
        try:
            agent = _get_agent(hass)
        except Exception as err:  # noqa: BLE001
            return self.json({"error": str(err)}, HTTPStatus.INTERNAL_SERVER_ERROR)
        return self.json(
            {
                "instance_uuid": agent.qiniu.instance_uuid,
                "prefix": agent.qiniu.prefix,
                "ha_version": agent.qiniu.ha_version,
                "bucket": agent.qiniu.bucket_name,
                # 配置目录取 HA 运行时值，前端不要写死路径
                "config_dir": hass.config.config_dir,
            }
        )


class CloudBackupListView(_BaseView):
    """备份列表。"""

    url = "/api/cloud_backup/list"
    name = "api:cloud_backup:list"

    async def get(self, request: web.Request, **kwargs: Any) -> web.Response:
        """返回云备份清单。"""
        hass: HomeAssistant = request.app["hass"]
        if not _is_admin(hass, request):
            return self._deny("需要管理员权限", HTTPStatus.FORBIDDEN)
        try:
            agent = _get_agent(hass)
            backups = await agent.async_list_backups()
        except Exception as err:  # noqa: BLE001
            LOGGER.exception("获取备份列表失败")
            return self.json({"error": str(err)}, HTTPStatus.INTERNAL_SERVER_ERROR)
        items = [
            {
                "backup_id": b.backup_id,
                "name": b.name,
                "filename": agent.filename_for(b.backup_id),
                "date": b.date,
                "size": b.size,
                "protected": b.protected,
                "homeassistant_version": b.homeassistant_version,
                "database_included": b.database_included,
            }
            for b in backups
        ]
        items.sort(key=lambda item: item["date"], reverse=True)
        return self.json({"backups": items})


class CloudBackupPrepareView(_BaseView):
    """开始下载并解析备份内容。"""

    url = "/api/cloud_backup/prepare"
    name = "api:cloud_backup:prepare"

    async def post(self, request: web.Request, **kwargs: Any) -> web.Response:
        """创建下载解析任务。"""
        hass: HomeAssistant = request.app["hass"]
        if not _is_admin(hass, request):
            return self._deny("需要管理员权限", HTTPStatus.FORBIDDEN)
        body = await self._json_body(request)
        backup_id = body.get("backup_id")
        if not backup_id:
            return self.json({"error": "缺少 backup_id"}, HTTPStatus.BAD_REQUEST)
        # 新任务开始前清掉旧任务记录
        _tasks(hass).clear()
        task = _new_task(hass, "prepare", backup_id, "准备中...")
        hass.async_create_task(_async_prepare_backup(hass, task, backup_id))
        return self.json({"task_id": task["id"]})


class CloudBackupTaskView(_BaseView):
    """查询任务进度。"""

    url = "/api/cloud_backup/task/{task_id}"
    name = "api:cloud_backup:task"

    async def get(self, request: web.Request, **kwargs: Any) -> web.Response:
        """返回任务状态。"""
        hass: HomeAssistant = request.app["hass"]
        if not _is_admin(hass, request):
            return self._deny("需要管理员权限", HTTPStatus.FORBIDDEN)
        task_id = request.match_info["task_id"]
        task = _tasks(hass).get(task_id)
        if task is None:
            return self.json_message("任务不存在", HTTPStatus.NOT_FOUND)
        return self.json(
            {
                "id": task["id"],
                "type": task["type"],
                "backup_id": task["backup_id"],
                "status": task["status"],
                "message": task["message"],
                "progress": task["progress"],
                "error": task["error"],
                "result": task["result"],
                "tree": task["tree"],
                "protected": task["protected"],
            }
        )


class CloudBackupRestoreView(_BaseView):
    """按勾选还原文件。"""

    url = "/api/cloud_backup/restore"
    name = "api:cloud_backup:restore"

    async def post(self, request: web.Request, **kwargs: Any) -> web.Response:
        """创建还原任务。"""
        hass: HomeAssistant = request.app["hass"]
        if not _is_admin(hass, request):
            return self._deny("需要管理员权限", HTTPStatus.FORBIDDEN)
        body = await self._json_body(request)
        backup_id = body.get("backup_id")
        files = body.get("files")
        if not backup_id or not isinstance(files, list) or not files:
            return self.json(
                {"error": "缺少 backup_id 或未选择任何文件"}, HTTPStatus.BAD_REQUEST
            )
        task = _new_task(hass, "restore", backup_id, "准备还原...")
        hass.async_create_task(
            _async_restore_files(hass, task, backup_id, [str(f) for f in files])
        )
        return self.json({"task_id": task["id"]})


class CloudBackupRestoreFullView(_BaseView):
    """整包还原（HA 会重启）。"""

    url = "/api/cloud_backup/restore_full"
    name = "api:cloud_backup:restore_full"

    async def post(self, request: web.Request, **kwargs: Any) -> web.Response:
        """启动整包还原。"""
        hass: HomeAssistant = request.app["hass"]
        if not _is_admin(hass, request):
            return self._deny("需要管理员权限", HTTPStatus.FORBIDDEN)
        body = await self._json_body(request)
        backup_id = body.get("backup_id")
        if not backup_id:
            return self.json({"error": "缺少 backup_id"}, HTTPStatus.BAD_REQUEST)
        try:
            await _async_restore_full(hass, backup_id, body.get("password"))
        except Exception as err:  # noqa: BLE001
            LOGGER.exception("整包还原启动失败")
            return self.json({"error": str(err)}, HTTPStatus.INTERNAL_SERVER_ERROR)
        return self.json({"started": True})


class CloudBackupDeleteView(_BaseView):
    """删除云备份。"""

    url = "/api/cloud_backup/delete"
    name = "api:cloud_backup:delete"

    async def post(self, request: web.Request, **kwargs: Any) -> web.Response:
        """删除云端备份。"""
        hass: HomeAssistant = request.app["hass"]
        if not _is_admin(hass, request):
            return self._deny("需要管理员权限", HTTPStatus.FORBIDDEN)
        body = await self._json_body(request)
        backup_id = body.get("backup_id")
        if not backup_id:
            return self.json({"error": "缺少 backup_id"}, HTTPStatus.BAD_REQUEST)
        try:
            agent = _get_agent(hass)
            await agent.async_delete_backup(backup_id)
        except Exception as err:  # noqa: BLE001
            LOGGER.exception("删除云备份失败")
            return self.json({"error": str(err)}, HTTPStatus.INTERNAL_SERVER_ERROR)
        return self.json({"deleted": True})


class CloudBackupCleanupView(_BaseView):
    """清理临时目录与任务记录。"""

    url = "/api/cloud_backup/cleanup"
    name = "api:cloud_backup:cleanup"

    async def post(self, request: web.Request, **kwargs: Any) -> web.Response:
        """清理临时文件。"""
        hass: HomeAssistant = request.app["hass"]
        if not _is_admin(hass, request):
            return self._deny("需要管理员权限", HTTPStatus.FORBIDDEN)
        tmp_dir = _tmp_dir()
        await hass.async_add_executor_job(shutil.rmtree, str(tmp_dir), True)
        _tasks(hass).clear()
        return self.json({"cleaned": True})


def _read_panel_js() -> str:
    """读取 panel.js（阻塞 IO，仅供 executor 调用）。"""
    return (Path(__file__).parent / "panel.js").read_text(encoding="utf-8")


async def async_setup_panel(hass: HomeAssistant) -> None:
    """注册侧边栏面板与接口。"""
    hass.data[DATA_PANEL] = {"tasks": {}}

    # 清理上次运行遗留的临时文件；顺带删掉旧版本放在 /config 下的下载目录
    await hass.async_add_executor_job(shutil.rmtree, str(_tmp_dir()), True)
    await hass.async_add_executor_job(
        shutil.rmtree, hass.config.path(LEGACY_TMP_DIR_NAME), True
    )

    # 面板 JS 只在启动时读一次，接口直接返回内存里的字符串
    panel_js = await hass.async_add_executor_job(_read_panel_js)

    hass.http.register_view(CloudBackupPanelJSView(panel_js))
    hass.http.register_view(CloudBackupInfoView())
    hass.http.register_view(CloudBackupListView())
    hass.http.register_view(CloudBackupPrepareView())
    hass.http.register_view(CloudBackupTaskView())
    hass.http.register_view(CloudBackupRestoreView())
    hass.http.register_view(CloudBackupRestoreFullView())
    hass.http.register_view(CloudBackupDeleteView())
    hass.http.register_view(CloudBackupCleanupView())

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=DOMAIN,
        webcomponent_name="cloud_backup-panel",
        module_url=MODULE_URL,
        require_admin=True,
        sidebar_title="云备份",
        sidebar_icon="mdi:cloud-clock",
    )
    LOGGER.info("侧边栏「云备份」面板已注册")


async def async_unload_panel(hass: HomeAssistant) -> None:
    """移除侧边栏面板。"""
    frontend.async_remove_panel(hass, DOMAIN)
    hass.data.pop(DATA_PANEL, None)
    LOGGER.info("侧边栏「云备份」面板已移除")

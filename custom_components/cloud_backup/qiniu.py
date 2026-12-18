"""七牛云存储封装。

对象路径约定（每个 HA 实例一个独立目录，便于列表与还原互不干扰）：

    HomeAssistant/<实例UUID>/<YYYY-MM-DD>_<backup_id>.tar
    HomeAssistant/<实例UUID>/<YYYY-MM-DD>_<backup_id>.tar.meta

实例 UUID 取自 HA 的 core.uuid，跨版本、跨重启保持不变；路径里不再放
HA 版本号，避免升级后旧备份“消失”。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from logging import getLogger
from urllib.parse import quote

import qiniu
from homeassistant.const import __version__ as current_version
from homeassistant.util import dt as dt_util
from homeassistant.util.json import load_json

LOGGER = getLogger(__package__)

# 对象根目录，下一层就是实例 UUID
PREFIX_ROOT = "HomeAssistant"

# 实例 UUID 在 hass.data 中的键（HA 启动时已加载）
INSTANCE_UUID_KEY = "core.uuid"

# 对象名日期前缀，统一 YYYY-MM-DD_
_DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_")

# 合法日期（YYYY-MM-DD），用于校验 backup.date
_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def instance_uuid(hass) -> str:
    """返回当前 HA 实例的唯一 ID（跨版本稳定）。"""
    try:
        uuid = hass.data.get(INSTANCE_UUID_KEY)
    except Exception:  # noqa: BLE001 - 极早期调用时 hass.data 可能不可用
        uuid = None
    if uuid:
        return uuid

    # 兜底：直接读 .storage/core.uuid（必须用 config 目录绝对路径，
    # 不能用相对路径，否则结果依赖进程工作目录）
    try:
        data = load_json(hass.config.path(".storage/core.uuid"), {})
        uuid = data["data"]["uuid"]
    except Exception:  # noqa: BLE001 - 文件不存在或格式异常
        LOGGER.warning("读取 core.uuid 失败，实例路径将退回 unknown")
        return "unknown"
    return uuid or "unknown"


def strip_date_prefix(name: str) -> str:
    """去掉 key 文件名上的日期前缀。"""
    return _DATE_PREFIX_RE.sub("", name)


def date_from_key(key: str) -> str:
    """从文件名里取出 YYYY-MM-DD，取不到返回 unknown。"""
    match = _ISO_DATE_RE.search(key.rsplit("/", 1)[-1])
    return match.group(0) if match else "unknown"


def is_current_key(prefix: str, key: str) -> bool:
    """判断 key 是否属于当前布局（实例目录下直接一级的 .tar）。"""
    if not key.startswith(prefix) or not key.endswith(".tar"):
        return False
    # 旧布局会在实例目录下多一层版本号目录，直接排除
    return "/" not in key[len(prefix) :]


def match_key(keys: list[str], backup_id: str) -> str | None:
    """在对象 key 列表里找出 backup_id 对应的 .tar。

    只认当前布局：``<YYYY-MM-DD>_<backup_id>.tar``（或直接用 backup_id 命名）。
    """
    for key in keys:
        if not key.endswith(".tar"):
            continue
        base = key.rsplit("/", 1)[-1][: -len(".tar")]
        if base == backup_id or strip_date_prefix(base) == backup_id:
            return key
    return None


class Qiniu:
    """七牛云 Kodo 封装，负责上传 / 删除 / 列举 / 下载备份对象。"""

    def __init__(self, hass, access_key: str, secret_key: str, bucket_name: str) -> None:
        self.hass = hass
        self.auth = qiniu.Auth(access_key, secret_key)
        self.bucket_name = bucket_name
        self.bucket = qiniu.BucketManager(self.auth)
        self.instance_uuid = instance_uuid(hass)
        self.ha_version = current_version
        # 单实例目录：HomeAssistant/<UUID>/
        self.prefix = f"{PREFIX_ROOT}/{self.instance_uuid}/"
        # 下载域名（首次使用时从七牛空间域名接口获取并缓存）
        self._domain: str = ""

    def validate(self) -> bool:
        """验证密钥与 bucket 是否可用（列举前缀下的对象）。"""
        try:
            _, _, info = self.bucket.list(self.bucket_name, self.prefix, None, 1, None)
            return info.status_code == 200
        except Exception:  # noqa: BLE001
            LOGGER.exception("七牛云校验失败")
            return False

    @staticmethod
    def _today() -> str:
        """返回用于对象名的日期前缀。"""
        return time.strftime("%Y-%m-%d", time.localtime())

    def key_for(self, backup_id: str, *, date: str | None = None) -> str:
        """由 backup_id 构造对象 key（带日期前缀，仅在实例目录内）。"""
        name_date = self._today()
        if date:
            candidate = date[:10]
            # backup.date 可能是 "unknown" 等非日期值，非法时退回今天
            if _ISO_DATE_RE.fullmatch(candidate):
                name_date = candidate
        return f"{self.prefix}{name_date}_{backup_id}.tar"

    def key_for_backup(self, backup) -> str:
        """按「HA版本_年-月-日_时.分_秒+微秒.tar」构造对象 key。

        例：``2026.12.2_2026-12-18_17.04_14929592.tar``
        date 不可解析时退回 ``<版本>_<今天>_<backup_id>.tar``。
        """
        version = backup.homeassistant_version or self.ha_version
        try:
            date = dt_util.parse_datetime(backup.date, raise_on_error=True)
            stamp = date.strftime("%Y-%m-%d_%H.%M_%S%f")
        except Exception:  # noqa: BLE001 - date 为 unknown 等异常值
            stamp = f"{self._today()}_{backup.backup_id}"
        return f"{self.prefix}{version}_{stamp}.tar"

    def upload_data(self, key: str, data: bytes) -> str:
        """上传内存中的字节数据（用于备份元数据）。"""
        token = self.auth.upload_token(self.bucket_name, key, 3600)
        ret, info = qiniu.put_data(token, key, data)
        if info.status_code != 200 or ret is None:
            raise RuntimeError(f"七牛云上传元数据失败: {info}")
        return key

    def delete(self, key: str) -> None:
        """删除指定对象。"""
        _, info = self.bucket.delete(self.bucket_name, key)
        if info.status_code != 200:
            raise RuntimeError(f"七牛云删除失败: {info}")

    def list_objects(self, prefix: str | None = None) -> list[dict]:
        """列出实例目录下的对象，返回 key 与实际大小（fsize）。"""
        items: list[dict] = []
        marker: str | None = None
        list_prefix = self.prefix if prefix is None else prefix
        while True:
            ret, _, info = self.bucket.list(
                self.bucket_name, list_prefix, marker, 1000, None
            )
            if info.status_code != 200 or ret is None:
                LOGGER.warning("列举七牛云对象失败: %s", info)
                break
            for item in ret.get("items", []):
                items.append(
                    {"key": item["key"], "size": int(item.get("fsize") or 0)}
                )
            marker = ret.get("marker")
            if not marker:
                break
        return items

    def list_keys(self, prefix: str | None = None) -> list[str]:
        """列出实例目录（含历史版本子目录）下的所有对象 key。"""
        return [item["key"] for item in self.list_objects(prefix)]

    def stat_size(self, key: str) -> int:
        """返回对象字节数，取不到时返回 0。"""
        try:
            ret, info = self.bucket.stat(self.bucket_name, key)
            if info.status_code == 200 and ret:
                return int(ret.get("fsize") or 0)
        except Exception as err:  # noqa: BLE001
            LOGGER.debug("读取对象大小失败 (%s): %s", key, err)
        return 0

    def _download_domain(self) -> str:
        """返回空间绑定的下载域名，自动从七牛获取并缓存。

        旧实现写死 ``<bucket>.qiniudn.com``，那是早已停用的默认域名，
        新空间会直接 404，表现为备份列表里大小恒为 0、日期为 unknown。
        """
        if self._domain:
            return self._domain

        domain = ""
        try:
            ret, info = self.bucket.bucket_domain(self.bucket_name)
            if info.status_code == 200 and isinstance(ret, list):
                names = [d for d in ret if isinstance(d, str) and d]
                # 优先用自定义域名；七牛自带测试域名只有 30 天有效期
                stable = [
                    d
                    for d in names
                    if "clouddn.com" not in d and "qiniudn.com" not in d
                ]
                if stable or names:
                    domain = (stable or names)[0]
        except Exception as err:  # noqa: BLE001
            LOGGER.warning("获取七牛空间域名失败: %s", err)

        if not domain:
            LOGGER.warning(
                "七牛空间 %s 没有可用下载域名，回退 %s.qiniudn.com",
                self.bucket_name,
                self.bucket_name,
            )
            domain = f"{self.bucket_name}.qiniudn.com"

        self._domain = domain
        return domain

    def _private_url(self, key: str) -> str:
        """返回私有下载链接。

        固定用 http：空间绑定的自定义域名只开了 http，没有证书，
        发 https 请求只会超时/握手失败，没必要先试一遍。
        """
        base = f"http://{self._download_domain()}/{quote(key, safe='/')}"
        return self.auth.private_download_url(base, expires=3600)

    def download(self, key: str, localfile: str) -> None:
        """下载对象到本地文件（父目录不存在时自动创建）。"""
        parent = os.path.dirname(localfile)
        if parent:
            os.makedirs(parent, exist_ok=True)
        urllib.request.urlretrieve(self._private_url(key), localfile)

    def download_data(self, key: str) -> bytes:
        """下载对象为字节数据（用于读取备份元数据）。"""
        with urllib.request.urlopen(self._private_url(key), timeout=30) as resp:
            return resp.read()

    def upload_backup_with_meta(
        self, localfile: str, metadata: dict, key: str | None = None
    ) -> str:
        """上传备份文件并把 AgentBackup 元数据作为 <key>.meta 一并上传。"""
        key = key or self.key_for(os.path.basename(localfile).removesuffix(".tar"))
        token = self.auth.upload_token(self.bucket_name, key, 3600)
        ret, info = qiniu.put_file(token, key, localfile)
        if info.status_code != 200 or ret is None:
            raise RuntimeError(f"七牛云上传失败: {info}")
        LOGGER.info("已上传备份到七牛云: %s", key)
        self.upload_data(key + ".meta", json.dumps(metadata).encode("utf-8"))
        return key

"""跨模块运行时状态：最近一次备份结果、传感器刷新回调。

传感器（sensor.py）与备份代理（backup.py）互不直接依赖，
通过 hass.data 上的这层薄封装传递「刚上传成功／失败」这类瞬时信息。
"""

from __future__ import annotations

from typing import Any, Callable, Coroutine

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import DOMAIN

RUNTIME_KEY = f"{DOMAIN}_runtime"


def runtime_store(hass: HomeAssistant) -> dict[str, Any]:
    """取得（必要时创建）运行时状态字典。"""
    return hass.data.setdefault(RUNTIME_KEY, {"last_result": None, "refresh": None})


def set_refresh_callback(
    hass: HomeAssistant, refresh: Callable[[], Coroutine[Any, Any, Any]] | None
) -> None:
    """登记传感器的按需刷新回调（平台卸载时传 None 注销）。"""
    runtime_store(hass)["refresh"] = refresh


def get_last_result(hass: HomeAssistant) -> dict[str, Any] | None:
    """返回最近一次上传结果。"""
    return runtime_store(hass).get("last_result")


def record_result(
    hass: HomeAssistant, ok: bool, message: str = "", backup_id: str | None = None
) -> None:
    """记录一次上传结果，并请求传感器立即刷新。"""
    store = runtime_store(hass)
    store["last_result"] = {
        "ok": ok,
        "message": message,
        "backup_id": backup_id,
        "at": dt_util.utcnow().isoformat(),
    }
    refresh = store.get("refresh")
    if refresh is not None:
        hass.async_create_task(refresh())

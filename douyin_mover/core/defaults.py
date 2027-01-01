"""2.0 默认值：默认设置、数据文件版本。"""

from __future__ import annotations

import copy

DATA_VERSION = 1

DEFAULT_SETTINGS = {
    # 限速（条 / 分钟；0 = 不限）
    "rate_limit_per_target_per_min": 10,
    "rate_limit_global_per_min": 30,
    # 去重窗口（秒）
    "dedupe_window_seconds": 86400,
    # 失败重试：最多尝试几次（含首次）+ 每次重试前等多久（秒）；间隔个数 = 尝试次数 - 1
    # 默认：首次 + 重试 3 次，分别等 5 秒 / 30 秒 / 2 分钟
    "retry_max_attempts": 4,
    "retry_backoff_seconds": [5, 30, 120],
    # 断线补拉（只记录不转发）
    "recovery_enabled": True,
    "recovery_conversations": 50,
    "recovery_messages": 50,
    # 内容：每条 QQ 消息最多多少字（超出按换行拆成多条发送，不截断；单条安全线 3500 字）
    "max_message_length": 1000,
    "max_media_per_batch": 9,
    # 运行
    "log_level": "INFO",
    # 告警：AstrBot 会话标识（UMO），留空 = 不发告警
    "alert_target": "",
}


DEFAULT_RETRY_WAIT = 5


def default_settings() -> dict:
    return copy.deepcopy(DEFAULT_SETTINGS)


def normalize_settings(settings: dict) -> dict:
    """让「最多尝试次数（含首次）」和「重试间隔」个数始终对应：间隔个数 = 次数 - 1。

    - 次数 = 1（不自动重试）：间隔清空；
    - 间隔多了：截掉多余的（按顺序取前 N-1 个）；
    - 间隔少了：用最后一个间隔补齐（一个都没有时补默认 5 秒）。
    """
    out = dict(settings)
    try:
        attempts = max(1, int(out.get("retry_max_attempts", DEFAULT_SETTINGS["retry_max_attempts"])))
    except (TypeError, ValueError):
        attempts = int(DEFAULT_SETTINGS["retry_max_attempts"])
    raw = out.get("retry_backoff_seconds")
    waits = list(raw) if isinstance(raw, list) else []
    need = attempts - 1
    if need <= 0:
        out["retry_backoff_seconds"] = []
    else:
        waits = waits[:need]
        fill = waits[-1] if waits else DEFAULT_RETRY_WAIT
        while len(waits) < need:
            waits.append(fill)
        out["retry_backoff_seconds"] = waits
    return out

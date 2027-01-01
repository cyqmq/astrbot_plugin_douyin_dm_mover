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
    # 失败重试：次数 + 退避间隔（秒）
    "retry_max_attempts": 3,
    "retry_backoff_seconds": [5, 30, 120],
    # 断线补拉（只记录不转发）
    "recovery_enabled": True,
    "recovery_conversations": 50,
    "recovery_messages": 50,
    # 内容
    "max_message_length": 1000,
    "max_media_per_batch": 9,
    # 运行
    "log_level": "INFO",
    # 告警：AstrBot 会话标识（UMO），留空 = 不发告警
    "alert_target": "",
}


def default_settings() -> dict:
    return copy.deepcopy(DEFAULT_SETTINGS)

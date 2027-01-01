"""抖音适配器：登录、接收、补拉报告、消息转换（不依赖 AstrBot）。"""

from __future__ import annotations

from .auth import CodeWaiter, LoginFlow, LoginResult, friendly_login_error, qr_state_of
from .converter import MessageConverter
from .enrich import VideoEnricher, apply_aweme_detail, item_id_of
from .names import NameResolver
from .receiver import Receiver
from .session import SessionStore, cookie_value, derive_device_id, resolve_device_id
from .source import DouyinSourceImpl

__all__ = [
    "CodeWaiter",
    "DouyinSourceImpl",
    "LoginFlow",
    "LoginResult",
    "MessageConverter",
    "NameResolver",
    "Receiver",
    "SessionStore",
    "VideoEnricher",
    "apply_aweme_detail",
    "cookie_value",
    "derive_device_id",
    "friendly_login_error",
    "item_id_of",
    "qr_state_of",
    "resolve_device_id",
]

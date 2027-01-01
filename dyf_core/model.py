"""平台中立的数据模型。core/ 只依赖本文件与 gateway/base.py 接口。"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class MessageType(str, Enum):
    """归一化消息类型。抖音 msg_type → MessageType 映射见 gateway/douyin/converter.py。"""

    TEXT = "text"
    IMAGE = "image"
    VIDEO_CARD = "video_card"
    EMOJI = "emoji"
    VOICE = "voice"
    OTHER = "other"


class AuthState(Enum):
    """登录态。OK=正常；EXPIRED=鉴权失败（禁止静默重连）；UNKNOWN=未知。"""

    OK = "ok"
    EXPIRED = "expired"
    UNKNOWN = "unknown"


@dataclass
class InboundMessage:
    """平台中立入站消息，由各 Gateway 产出，转发核心只处理本结构。"""

    source_platform: str
    message_id: str
    conversation_id: str
    peer_id: str | None
    peer_name: str
    type: MessageType
    text: str
    media_urls: list[str] = field(default_factory=list)
    video_url: str = ""  # 视频直链（去水印，详情拉取后填充）
    card: dict | None = None
    timestamp: int = 0
    is_outgoing: bool = False
    raw: dict = field(default_factory=dict)
    conversation_type: int = 1  # 1=单聊 c2c, 2=群聊 group
    group_id: str | None = None  # 群聊时为群 ID（纯数字 conversation_id）
    sender_id: str | None = None  # 发送者 uid（群聊时=群成员）
    sender_sec_uid: str | None = None  # 发送者 sec_uid（批量拉昵称/头像接口用）

    def to_dict(self) -> dict:
        """返回可 JSON 序列化的 dict（枚举 → 字符串）。"""
        d = {
            "source_platform": self.source_platform,
            "message_id": self.message_id,
            "conversation_id": self.conversation_id,
            "peer_id": self.peer_id,
            "peer_name": self.peer_name,
            "type": self.type.value,
            "text": self.text,
            "media_urls": list(self.media_urls),
            "video_url": self.video_url,
            "card": self.card,
            "timestamp": int(self.timestamp),
            "is_outgoing": self.is_outgoing,
            "raw": self.raw,
            "conversation_type": int(self.conversation_type),
            "group_id": self.group_id,
            "sender_id": self.sender_id,
            "sender_sec_uid": self.sender_sec_uid,
        }
        return d

    @classmethod
    def from_dict(cls, data: dict) -> InboundMessage:
        """从 to_dict() 产物还原，type 字符串 → 枚举。"""
        d = dict(data)
        t = d.get("type")
        d["type"] = t if isinstance(t, MessageType) else MessageType(str(t))
        return cls(**d)


@dataclass
class GatewayEvent:
    """网关上报给插件的状态/告警事件。"""

    kind: str  # started | message | auth_failure | disconnect | reconnect | error | stopped
    detail: str = ""


class DeliveryResult:
    """单目标投递结果。"""

    def __init__(self, target: str, ok: bool, error: str = ""):
        self.target = target
        self.ok = ok
        self.error = error

    def __repr__(self) -> str:
        return f"DeliveryResult(target={self.target!r}, ok={self.ok}, error={self.error!r})"


# ---- 积木（推送模板/消息草稿）----
# 占位符积木（data 为空，token 由 type 派生；与 _ALLOWED_PLACEHOLDERS 一致）
PLACEHOLDER_BLOCK_TYPES = (
    "source", "peer_name", "time", "title", "desc", "link", "image_url",
)
BLOCK_TYPES = (*PLACEHOLDER_BLOCK_TYPES, "image", "video", "text", "divider", "button")

# 扁平卡 kind 白名单（测试页几何装配模型：type=粗分类，kind=细类型内容语义）
# type 与前端 B 区 KIND_INFO 的 type 字段一致；required 为必填字段（label/url/value）
FLAT_KIND_INFO = {
    "text":      {"type": "text",    "required": ["label"]},
    "title":     {"type": "text",    "required": ["label"]},
    "desc":      {"type": "text",    "required": ["label"]},
    "image":     {"type": "image",   "required": []},        # 转发图片：说明可选
    "image_url": {"type": "image",   "required": ["url"]},   # 自定义地址图片
    "video":     {"type": "image",   "required": []},        # 转发视频：说明可选
    "video_url": {"type": "image",   "required": ["url"]},   # 自定义地址视频
    "gif":       {"type": "image",   "required": ["url"]},
    "button":    {"type": "button",  "required": ["label"]}, # 跳转链接可选；style 可选（4 预设色）
    "link":      {"type": "button",  "required": ["label"]},
    "divider":   {"type": "divider", "required": []},
    "gap":       {"type": "divider", "required": []},        # value(px) 可选，有默认
}

# 按钮预设色（AstrBot 富媒体按钮 Button.Style 预设；任意 hex 无法下发，仅接受白名单）
BUTTON_STYLES = ("primary", "default", "success", "danger")


def _validate_flat_block(b: dict) -> str | None:
    """校验扁平卡（测试页）：kind 白名单 + type/kind 一致性 + 必填字段。"""
    kind = str(b.get("kind") or "")
    info = FLAT_KIND_INFO.get(kind)
    if not info:
        return f"非法积木 kind: {kind!r}（允许: {', '.join(FLAT_KIND_INFO)}）"
    if b.get("type") != info["type"]:
        return f"积木 kind {kind!r} 的 type 必须为 {info['type']!r}"
    for k in info["required"]:
        v = b.get(k)
        if v is None or not str(v).strip():
            return f"{kind} 积木缺少 {k}"
    if kind in ("button", "link"):
        st = b.get("style")
        if st is not None and str(st) not in BUTTON_STYLES:
            return f"{kind} 积木 style 非法: {st!r}（允许: {', '.join(BUTTON_STYLES)}）"
    return None


def validate_block(b: dict) -> str | None:
    """校验单个积木：type 白名单 + 按类型必填字段。返回错误信息或 None。

    扁平卡（测试页几何装配，无 data 且有 kind）走 _validate_flat_block；
    主线 data 结构积木（必有 data dict）原样保留。
    """
    if not isinstance(b, dict):
        return "积木必须是对象"
    t = b.get("type")
    if t not in BLOCK_TYPES:
        return f"非法积木类型: {t!r}（允许: {', '.join(BLOCK_TYPES)}）"
    # 扁平卡（测试页几何装配）：无 data 且有 kind → 按 kind 校验（主线块必有 data dict，不误伤）
    if b.get("data") is None and b.get("kind") is not None:
        return _validate_flat_block(b)
    d = b.get("data") or {}
    if not isinstance(d, dict):
        return f"积木 {t} 的 data 必须是对象"
    if t == "text" and not str(d.get("text", "")).strip():
        return "text 积木缺少 text"
    if t == "button":
        # 按钮不可配置：无必填/格式约束，恒跳转视频链接（{link}）
        return None
    return None

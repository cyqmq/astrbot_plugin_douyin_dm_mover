"""2.0 领域模型：纯数据结构，不依赖 I/O、AstrBot 或任何适配器。"""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

# ---- 枚举值：字符串常量，方便 JSON 存储与前后端共用 ----
MESSAGE_KINDS = ("text", "image", "video_card", "emoji", "voice", "other")
MESSAGE_KIND_TEXT = {
    "text": "文本",
    "image": "图片",
    "video_card": "视频卡片",
    "emoji": "表情",
    "voice": "语音",
    "other": "其他",
}
SOURCE_KINDS = ("private", "group")
TARGET_KINDS = ("group", "private")
ACTIVITY_KINDS = ("received", "forwarded", "failed", "recovered", "state")
ACTIVITY_KIND_TEXT = {
    "received": "收到消息",
    "forwarded": "已转发",
    "failed": "发送失败",
    "recovered": "断线补回",
    "state": "状态变化",
}
JOB_STATUSES = ("pending", "sending", "done", "failed")  # failed = 死信（重试用完或再试也没用）
ACCOUNT_STATES = ("stopped", "logging_in", "online", "reconnecting", "needs_login")
ACCOUNT_STATE_TEXT = {
    "stopped": "未启动",
    "logging_in": "正在登录",
    "online": "在线",
    "reconnecting": "正在重连",
    "needs_login": "需要重新登录",
}
RECEIVER_STATES = ("stopped", "connecting", "receiving", "reconnecting", "needs_login")
RECEIVER_STATE_TEXT = {
    "stopped": "未开始接收",
    "connecting": "正在连接",
    "receiving": "接收正常",
    "reconnecting": "正在重连",
    "needs_login": "登录已失效",
}

RECOVERY_REASONS = {
    "first_connect": "首次连接，建立位置记录",
    "disconnect": "连接断开后重连",
    "heartbeat_timeout": "长时间没有收到数据，判定连接僵死",
    "server_close": "服务器主动断开",
    "manual": "手动补拉",
    "unknown": "未知原因",
}


def new_id(prefix: str) -> str:
    """生成带前缀的短 id（用于新建规则等）。"""
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _fmt_gap(seconds: float) -> str:
    sec = max(0, round(seconds))
    if sec < 60:
        return f"{sec} 秒"
    if sec < 3600:
        return f"{sec // 60} 分 {sec % 60} 秒"
    if sec < 86400:
        return f"{sec // 3600} 小时 {(sec % 3600) // 60} 分"
    return f"{sec // 86400} 天 {(sec % 86400) // 3600} 小时"


# ============================================================
# 消息
# ============================================================


@dataclass
class Source:
    """消息来源：私聊 = 好友；群聊 = 群 + 群成员。"""

    kind: str  # private | group
    chat_id: str  # 好友 uid（私聊）或群 id（群聊）
    chat_name: str = ""
    sender_id: str = ""  # 私聊时等于 chat_id
    sender_name: str = ""  # 私聊时等于 chat_name

    def __post_init__(self) -> None:
        if not self.sender_id:
            self.sender_id = self.chat_id
        if not self.sender_name:
            self.sender_name = self.chat_name


@dataclass
class Media:
    type: str  # image | video | emoji | voice
    url: str
    cover: str = ""


@dataclass
class IncomingMessage:
    """归一化后的入站消息。id 即去重键（会话 id + 原始消息 id）。"""

    id: str
    source: Source
    kind: str = "text"  # MESSAGE_KINDS 之一
    text: str = ""
    title: str = ""
    link: str = ""
    media: list[Media] = field(default_factory=list)
    ts: float = field(default_factory=time.time)
    recovered: bool = False  # True = 断线补拉回来的历史消息（只记录不转发）


# ============================================================
# 规则（持久化到数据目录的 JSON）
# ============================================================


@dataclass
class SourceRef:
    kind: str  # private | group
    id: str


@dataclass
class Match:
    sources: list[SourceRef] = field(default_factory=list)  # 空 = 全部来源
    types: list[str] = field(default_factory=list)  # 空 = 全部类型


@dataclass
class TargetRef:
    adapter_id: str  # AstrBot 平台实例 id
    kind: str  # group | private
    target_id: str  # 群号或 QQ 号


@dataclass
class Route:
    id: str
    name: str
    enabled: bool = True
    fallback: bool = False  # 兜底规则：仅当没有其他规则命中时使用
    match: Match = field(default_factory=Match)
    targets: list[TargetRef] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "enabled": self.enabled,
            "fallback": self.fallback,
            "match": {
                "sources": [{"kind": s.kind, "id": s.id} for s in self.match.sources],
                "types": list(self.match.types),
            },
            "targets": [
                {
                    "adapter_id": t.adapter_id,
                    "kind": t.kind,
                    "target_id": t.target_id,
                }
                for t in self.targets
            ],
        }

    @classmethod
    def from_dict(cls, data: Any) -> Route:
        data = data if isinstance(data, dict) else {}
        m = data.get("match") if isinstance(data.get("match"), dict) else {}
        sources: list[SourceRef] = []
        for s in m.get("sources") or []:
            if isinstance(s, dict) and s.get("kind") in SOURCE_KINDS and str(s.get("id") or ""):
                sources.append(SourceRef(kind=str(s["kind"]), id=str(s["id"])))
        targets: list[TargetRef] = []
        for t in data.get("targets") or []:
            if not isinstance(t, dict):
                continue
            adapter_id = str(t.get("adapter_id") or "")
            kind = str(t.get("kind") or "")
            target_id = str(t.get("target_id") or "")
            if not adapter_id or kind not in TARGET_KINDS or not target_id:
                continue
            targets.append(TargetRef(adapter_id=adapter_id, kind=kind, target_id=target_id))
        types = [str(x) for x in (m.get("types") or []) if str(x) in MESSAGE_KINDS]
        return cls(
            id=str(data.get("id") or new_id("route")),
            name=str(data.get("name") or "未命名规则"),
            enabled=bool(data.get("enabled", True)),
            fallback=bool(data.get("fallback", False)),
            match=Match(sources=sources, types=types),
            targets=targets,
        )


# ============================================================
# 待发送内容与投递任务
# ============================================================


@dataclass
class RenderedMessage:
    """排版后的可发送单元：一段文字 + 若干媒体（图片 / 视频 / 表情 / 语音）。"""

    text: str = ""
    media: list[Media] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"text": self.text, "media": [asdict(m) for m in self.media]}

    @classmethod
    def from_dict(cls, data: Any) -> RenderedMessage:
        data = data if isinstance(data, dict) else {}
        media: list[Media] = []
        for m in data.get("media") or []:
            if isinstance(m, dict):
                media.append(Media(type=str(m.get("type") or ""), url=str(m.get("url") or ""), cover=str(m.get("cover") or "")))
        return cls(text=str(data.get("text") or ""), media=media)


@dataclass
class DeliveryJob:
    id: str
    message_id: str
    route_id: str
    target: TargetRef
    payload: list[RenderedMessage] = field(default_factory=list)
    status: str = "pending"  # JOB_STATUSES 之一
    attempts: int = 0
    next_at: float = 0.0
    last_error: str = ""
    created_at: float = field(default_factory=time.time)
    progress: int = 0  # 这条消息拆成多条 QQ 消息发时，已经发出去几条（重试从下一条接着发，不重发已成功的）


# ============================================================
# 活动与补拉报告
# ============================================================


@dataclass
class ActivityEvent:
    ts: float = field(default_factory=time.time)
    kind: str = "received"  # received | forwarded | failed | recovered | state
    ok: bool = True
    summary: str = ""
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class RecoveryReport:
    """断线补拉报告：只记录并分析原因，不转发。"""

    ts: float = field(default_factory=time.time)
    reason: str = "unknown"  # RECOVERY_REASONS 的键
    gap_seconds: float = 0.0  # 距上次在线多久
    conversations: int = 0  # 检查的会话数
    recovered: int = 0  # 补回的消息数
    conversations_detail: list[dict[str, Any]] = field(default_factory=list)
    note: str = ""
    ok: bool = True  # False = 补拉/建立位置记录失败（note 里是原因）

    def reason_text(self) -> str:
        return RECOVERY_REASONS.get(self.reason, RECOVERY_REASONS["unknown"])

    def summary(self) -> str:
        why = self.reason_text()
        if not self.ok:
            return f"{why}：没有完成（{self.note or '未知原因'}）"
        if self.reason == "first_connect":
            return f"{why}（{self.conversations} 个会话）"
        parts = [why]
        if self.gap_seconds > 0:
            parts.append(f"离线约 {_fmt_gap(self.gap_seconds)}")
        if self.recovered:
            parts.append(f"补回 {self.recovered} 条消息（{self.conversations} 个会话），只记录不转发")
        else:
            parts.append(f"检查了 {self.conversations} 个会话，没有漏消息")
        return "，".join(parts)


# ============================================================
# 账号与来源状态（端口返回值）
# ============================================================


@dataclass
class QrCodeInfo:
    url: str = ""
    image_base64: str = ""
    state: str = "pending"  # pending | scanned | confirmed | expired | failed
    expires_at: float = 0.0
    detail: str = ""


@dataclass
class SourceStatus:
    state: str = "stopped"  # ACCOUNT_STATES 之一
    nickname: str = ""
    avatar: str = ""
    last_error: str = ""
    mfa_waiting: bool = False
    mfa_mobile: str = ""
    connected_at: float = 0.0
    last_message_at: float = 0.0

"""2.0 领域模型：纯数据结构，不依赖 I/O、AstrBot 或任何适配器。"""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

# ---- 枚举值：字符串常量，方便 JSON 存储与前后端共用 ----
MESSAGE_KINDS = ("text", "image", "video_card", "emoji", "voice", "other")
SOURCE_KINDS = ("private", "group")
TARGET_KINDS = ("group", "private")
TEMPLATE_MODES = ("auto", "markdown", "media")
ACTIVITY_KINDS = ("received", "forwarded", "failed", "recovered", "state")
JOB_STATUSES = ("pending", "sending", "done", "failed")
ACCOUNT_STATES = ("stopped", "logging_in", "online", "reconnecting", "needs_login")
RECEIVER_STATES = ("stopped", "connecting", "receiving", "reconnecting", "needs_login")

RECOVERY_REASONS = {
    "first_connect": "首次连接，建立位置记录",
    "disconnect": "连接断开后重连",
    "heartbeat_timeout": "长时间没有收到数据，判定连接僵死",
    "server_close": "服务器主动断开",
    "manual": "手动补拉",
    "unknown": "未知原因",
}


def new_id(prefix: str) -> str:
    """生成带前缀的短 id（用于新建规则 / 模板 / 积木）。"""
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
# 规则与模板（持久化到数据目录的 JSON）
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
    templates: list[str] = field(default_factory=list)  # 模板 id 有序列表；空 = 默认模板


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
                    "templates": list(t.templates),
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
            tpls = [str(x) for x in (t.get("templates") or []) if str(x)]
            targets.append(TargetRef(adapter_id=adapter_id, kind=kind, target_id=target_id, templates=tpls))
        types = [str(x) for x in (m.get("types") or []) if str(x) in MESSAGE_KINDS]
        return cls(
            id=str(data.get("id") or new_id("route")),
            name=str(data.get("name") or "未命名规则"),
            enabled=bool(data.get("enabled", True)),
            fallback=bool(data.get("fallback", False)),
            match=Match(sources=sources, types=types),
            targets=targets,
        )


@dataclass
class Template:
    id: str
    name: str
    mode: str = "auto"  # auto | markdown | media
    blocks: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "mode": self.mode,
            "blocks": [dict(b) for b in self.blocks if isinstance(b, dict)],
        }

    @classmethod
    def from_dict(cls, data: Any) -> Template:
        data = data if isinstance(data, dict) else {}
        mode = str(data.get("mode") or "auto")
        blocks = data.get("blocks") if isinstance(data.get("blocks"), list) else []
        return cls(
            id=str(data.get("id") or new_id("tpl")),
            name=str(data.get("name") or "未命名模板"),
            mode=mode if mode in TEMPLATE_MODES else "auto",
            blocks=[dict(b) for b in blocks if isinstance(b, dict)],
        )


# ============================================================
# 渲染结果与投递任务
# ============================================================


@dataclass
class Button:
    label: str
    url: str = ""
    style: str = "primary"  # primary | default | success | danger


@dataclass
class RenderedMessage:
    """渲染器输出的可发送单元（预览与实际发送同源）。"""

    text: str = ""
    mode: str = "plain"  # plain | markdown | media
    media: list[Media] = field(default_factory=list)
    buttons: list[Button] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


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

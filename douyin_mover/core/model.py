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
ACTIVITY_KINDS = ("received", "forwarded", "failed", "media_failed", "recovered", "state", "skipped", "ignored")
ACTIVITY_KIND_TEXT = {
    "received": "收到消息",
    "forwarded": "已送达",
    "failed": "发送失败",
    "media_failed": "媒体下载失败",
    "recovered": "断线补回",
    "state": "状态变化",
    "skipped": "已跳过",
    "ignored": "已忽略",
}
SKIP_REASON_TEXT = {
    "no_rule": "没有规则命中",
    "duplicate": "重复消息",
    "empty": "没有可发送的内容",
    "gap": "断线补回（只记录不转发）",
}
# 失败分类：决定待处理事项里能不能「立即重试」
FAILURE_RETRYABLE = "retryable"  # 可重试（重试用完仍失败，可手动再试）
FAILURE_UNCERTAIN = "uncertain"  # 不确定是否已送达（可手动再试）
FAILURE_NON_RETRYABLE = "non_retryable"  # 再试也没用（平台不存在、内容为空等）
FAILURE_KINDS = (FAILURE_RETRYABLE, FAILURE_UNCERTAIN, FAILURE_NON_RETRYABLE)
RETRYABLE_FAILURES = (FAILURE_RETRYABLE, FAILURE_UNCERTAIN)
PENDING_TYPES = ("send_failed", "login_expired", "media_download_failed", "voice_transcode_failed")
PENDING_TYPE_TEXT = {
    "send_failed": "发送失败",
    "login_expired": "抖音登录失效",
    "media_download_failed": "媒体下载失败",
    "voice_transcode_failed": "语音转码失败",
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
    sources: list[SourceRef] = field(default_factory=list)  # 空 = 全部来源；id 为空 = 这一类全部（所有私聊 / 所有群聊）
    types: list[str] = field(default_factory=list)  # 空 = 全部类型
    keywords_include: list[str] = field(default_factory=list)  # 消息文字里出现任意一个才算命中
    keywords_exclude: list[str] = field(default_factory=list)  # 消息文字里出现任意一个就不命中


def _clean_keywords(value: Any) -> list[str]:
    """关键词列表清洗：去空白、去空项、去重（保持顺序）。"""
    out: list[str] = []
    for item in value if isinstance(value, list) else []:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


@dataclass
class TargetRef:
    adapter_id: str  # AstrBot 平台实例 id
    kind: str  # group | private
    target_id: str  # 群号或 QQ 号

    def to_dict(self) -> dict:
        return {"adapter_id": self.adapter_id, "kind": self.kind, "target_id": self.target_id}


def target_key_of(target: TargetRef) -> str:
    return f"{target.adapter_id}:{target.kind}:{target.target_id}"


@dataclass
class TargetResource:
    """QQ 目标资源（独立于规则，可被多条规则引用、可在界面里单独测试）。"""

    id: str = field(default_factory=lambda: new_id("tgt"))
    adapter: str = ""  # AstrBot 平台实例 id
    kind: str = "group"  # group | private
    value: str = ""  # 群号或 QQ 号（草稿目标可以为空）
    display_name: str = ""  # 群名 / 备注名
    remark: str = ""
    enabled: bool = True
    draft: bool = False  # 草稿：还没填群号/QQ 号，不能被规则引用
    default_template_id: str = ""  # 这个目标默认用的模板；空 = 内置默认模板
    last_test_at: float = 0.0
    last_test_ok: bool | None = None

    def is_draft(self) -> bool:
        return bool(self.draft) or not str(self.value or "").strip()

    def ref(self) -> TargetRef:
        return TargetRef(adapter_id=self.adapter, kind=self.kind, target_id=str(self.value or ""))

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "adapter": self.adapter,
            "kind": self.kind,
            "value": str(self.value or ""),
            "display_name": self.display_name,
            "remark": self.remark,
            "enabled": bool(self.enabled),
            "draft": self.is_draft(),
            "default_template_id": self.default_template_id,
            "last_test_at": float(self.last_test_at or 0.0),
            "last_test_ok": self.last_test_ok,
        }

    @classmethod
    def from_dict(cls, data: Any) -> TargetResource:
        data = data if isinstance(data, dict) else {}
        value = str(data.get("value") or "").strip()
        last_ok = data.get("last_test_ok")
        return cls(
            id=str(data.get("id") or "").strip() or new_id("tgt"),
            adapter=str(data.get("adapter") or data.get("adapter_id") or "").strip(),
            kind=str(data.get("kind") or "group").strip(),
            value=value,
            display_name=str(data.get("display_name") or "").strip(),
            remark=str(data.get("remark") or "").strip(),
            enabled=bool(data.get("enabled", True)),
            draft=bool(data.get("draft", False)) or not value,
            default_template_id=str(data.get("default_template_id") or "").strip(),
            last_test_at=_to_float(data.get("last_test_at")),
            last_test_ok=last_ok if isinstance(last_ok, bool) else None,
        )


@dataclass
class RouteTarget:
    """规则里的目标项：引用目标资源 + 这个规则给它用的模板（空 = 用目标默认模板）。"""

    target_id: str
    template_id: str = ""


@dataclass
class Route:
    id: str
    name: str
    enabled: bool = True
    fallback: bool = False  # 兜底规则：仅当没有其他规则命中时使用
    match: Match = field(default_factory=Match)
    target_refs: list[RouteTarget] = field(default_factory=list)  # 持久化：目标资源 id + 模板 id
    targets: list[TargetRef] = field(default_factory=list)  # 运行时：由服务层按目标资源解析出来
    target_templates: dict[str, str] = field(default_factory=dict)  # 运行时：目标键 → 模板 id

    def template_for(self, target: TargetRef) -> str:
        """这条规则给某个目标指定的模板 id（空 = 没指定）。"""
        return str(self.target_templates.get(target_key_of(target)) or "")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "enabled": self.enabled,
            "fallback": self.fallback,
            "match": {
                "sources": [{"kind": s.kind, "id": s.id} for s in self.match.sources],
                "types": list(self.match.types),
                "keywords_include": list(self.match.keywords_include),
                "keywords_exclude": list(self.match.keywords_exclude),
            },
            # 持久化写法是「目标资源引用」；没有引用时退回旧的内嵌写法（兼容从旧数据直接加载的规则）
            "targets": [
                {"target_id": t.target_id, "template_id": t.template_id}
                for t in self.target_refs
            ]
            or [t.to_dict() for t in self.targets],
        }

    @classmethod
    def from_dict(cls, data: Any) -> Route:
        data = data if isinstance(data, dict) else {}
        m = data.get("match") if isinstance(data.get("match"), dict) else {}
        sources: list[SourceRef] = []
        for s in m.get("sources") or []:
            # id 为空串 = 这一类全部（所有私聊 / 所有群聊），是合法写法；缺少 id 字段的旧脏数据仍然跳过
            if isinstance(s, dict) and s.get("kind") in SOURCE_KINDS and "id" in s and isinstance(s.get("id"), str):
                sources.append(SourceRef(kind=str(s["kind"]), id=str(s["id"]).strip()))
        refs: list[RouteTarget] = []
        inline: list[TargetRef] = []
        for t in data.get("targets") or []:
            if not isinstance(t, dict):
                continue
            if str(t.get("target_id") or "").strip() and not t.get("adapter_id"):
                refs.append(
                    RouteTarget(
                        target_id=str(t["target_id"]).strip(),
                        template_id=str(t.get("template_id") or "").strip(),
                    )
                )
                continue
            adapter_id = str(t.get("adapter_id") or "")
            kind = str(t.get("kind") or "")
            target_id = str(t.get("target_id") or "")
            if not adapter_id or kind not in TARGET_KINDS or not target_id:
                continue
            inline.append(TargetRef(adapter_id=adapter_id, kind=kind, target_id=target_id))
        types = [str(x) for x in (m.get("types") or []) if str(x) in MESSAGE_KINDS]
        return cls(
            id=str(data.get("id") or new_id("route")),
            name=str(data.get("name") or "未命名规则"),
            enabled=bool(data.get("enabled", True)),
            fallback=bool(data.get("fallback", False)),
            match=Match(
                sources=sources,
                types=types,
                keywords_include=_clean_keywords(m.get("keywords_include")),
                keywords_exclude=_clean_keywords(m.get("keywords_exclude")),
            ),
            target_refs=refs,
            targets=inline,
        )


@dataclass
class Template:
    """消息模板（流式纵向布局 + Row 行容器 + 语义积木）。blocks 是 JSON 友好的 dict 列表。"""

    id: str = field(default_factory=lambda: new_id("tpl"))
    name: str = ""
    blocks: list[dict[str, Any]] = field(default_factory=list)
    builtin: bool = False  # 内置默认模板：不能删、不能改（可以复制后改）
    preset: str = ""  # 从哪个预设创建（群消息卡 / 视频卡片（封面+链接） / 纯文本提醒）
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "blocks": [dict(b) if isinstance(b, dict) else b for b in self.blocks],
            "builtin": bool(self.builtin),
            "preset": self.preset,
            "created_at": float(self.created_at or 0.0),
            "updated_at": float(self.updated_at or 0.0),
        }

    @classmethod
    def from_dict(cls, data: Any) -> Template:
        data = data if isinstance(data, dict) else {}
        blocks = data.get("blocks")
        return cls(
            id=str(data.get("id") or "").strip() or new_id("tpl"),
            name=str(data.get("name") or "").strip(),
            blocks=[b for b in blocks if isinstance(b, dict)] if isinstance(blocks, list) else [],
            builtin=bool(data.get("builtin", False)),
            preset=str(data.get("preset") or ""),
            created_at=_to_float(data.get("created_at")),
            updated_at=_to_float(data.get("updated_at")),
        )


def _to_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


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
    ignored: bool = False  # 用户已忽略这条失败（仍算失败，但不再出现在待处理里）
    ignored_at: float = 0.0
    failure_kind: str = ""  # FAILURE_KINDS 之一：决定能不能「立即重试」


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
class PendingIssue:
    """需要用户处理的问题（媒体下载失败 / 语音转码失败等；登录失效和发送失败另有来源）。"""

    id: str = field(default_factory=lambda: new_id("issue"))
    type: str = "media_download_failed"  # PENDING_TYPES 之一
    status: str = "open"  # open | ignored | resolved
    summary: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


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

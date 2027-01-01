"""抖音原始推送帧 → 2.0 领域消息 IncomingMessage（纯逻辑，无网络）。

消息类型白名单（其余一律降级为 other，不崩不丢连接）：
  7 文本 / 27 图片 / 5 表情 / 17 语音 / 8 分享视频卡片 / 77、110 图集分享（带分享 id）
跳过：50001 已读回执 / 50002 消息扩展、自己发出的消息、陌生人私信、空会话帧。

面向用户的字段只用昵称，绝不回退到 UID（UID 只放在 chat_id / sender_id 里做标识）。
"""
from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable

from ..core.model import IncomingMessage, Media, Source
from ._log import logger
from .peer import is_outgoing, resolve_conv, resolve_peer

SKIP_TYPES = {50001, 50002}
VIDEO_CARD_TYPES = {8}
ALBUM_SHARE_TYPES = {77, 110}

NicknameProvider = Callable[..., str]
ChatNameProvider = Callable[..., str]


def _timestamp_of(raw: dict) -> float:
    """统一消息时间（秒）：优先 create_time / msg_time，兼容毫秒，兜底当前时间。"""
    for key in ("msg_time", "create_time", "timestamp", "msg_timestamp"):
        v = raw.get(key)
        if v in (None, ""):
            continue
        try:
            ts = int(v)
        except (TypeError, ValueError):
            continue
        if ts <= 0:
            continue
        return float(ts // 1000 if ts > 10**11 else ts)
    return float(int(time.time()))


def _first_url(obj) -> str:
    """兼容直接传字符串 URL、dict 里的 url_list/origin_url_list、或单个 url 字段。"""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        url_list = obj.get("url_list") or obj.get("origin_url_list") or []
        if isinstance(url_list, list) and url_list:
            return str(url_list[0])
        u = obj.get("url")
        if isinstance(u, str):
            return u
    return ""


def _normalize_content(content) -> dict:
    """content 兼容 dict / JSON 字符串 / bytes；无法解析为 dict 时返回 {}。"""
    if isinstance(content, dict):
        return content
    if isinstance(content, (bytes, bytearray)):
        content = bytes(content).decode("utf-8", errors="replace")
    if isinstance(content, str) and content.strip():
        try:
            parsed = json.loads(content)
        except Exception:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _as_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def message_id_of(raw: dict, conversation_id: str) -> str:
    """去重键：会话 id + 原始消息 id（服务端 id 优先，其次客户端 id，再其次会话内序号）。"""
    server_id = str(raw.get("server_message_id") or "").strip()
    client_id = str(raw.get("client_message_id") or "").strip()
    raw_id = server_id if server_id and server_id != "0" else client_id
    if raw_id and raw_id != "0":
        return f"{conversation_id}:{raw_id}"
    idx = str(
        raw.get("index_in_conversation_v2") or raw.get("index_in_conversation") or ""
    ).strip()
    if idx and idx != "0":
        return f"{conversation_id}:i{idx}"
    fingerprint = "|".join(
        [
            conversation_id,
            str(raw.get("sender") or ""),
            str(raw.get("message_type") or ""),
            str(raw.get("create_time") or ""),
            str(raw.get("content_text") or ""),
        ]
    )
    digest = hashlib.sha1(fingerprint.encode("utf-8", errors="replace")).hexdigest()[:12]
    return f"{conversation_id}:h{digest}"


class MessageConverter:
    """按当前 self_uid 把原始帧转成 2.0 的 IncomingMessage。

    - self_uid_provider: 可调用，返回当前登录账号 uid（int 或 None）
    - nickname_provider(uid, sec_uid) -> 昵称（空串 = 未知，不回退 UID）
    - chat_name_provider(chat_id, kind) -> 会话显示名（群名 / 好友昵称）
    """

    def __init__(
        self,
        self_uid_provider: Callable[[], int | None],
        nickname_provider: NicknameProvider | None = None,
        chat_name_provider: ChatNameProvider | None = None,
    ):
        self._uid_provider = self_uid_provider
        self._nickname_provider = nickname_provider
        self._chat_name_provider = chat_name_provider

    @property
    def self_uid(self) -> int | None:
        try:
            return self._uid_provider()
        except Exception:
            return None

    def _nickname(self, uid, sec_uid: str = "") -> str:
        if self._nickname_provider is None:
            return ""
        try:
            return str(self._nickname_provider(uid, sec_uid) or "")
        except TypeError:
            try:
                return str(self._nickname_provider(uid) or "")
            except Exception:
                return ""
        except Exception:
            return ""

    def _chat_name(self, chat_id: str, kind: str, fallback: str = "") -> str:
        if self._chat_name_provider is not None:
            try:
                name = str(self._chat_name_provider(chat_id, kind) or "")
            except TypeError:
                try:
                    name = str(self._chat_name_provider(chat_id) or "")
                except Exception:
                    name = ""
            except Exception:
                name = ""
            if name:
                return name
        return fallback

    def convert(self, raw: dict, *, recovered: bool = False) -> IncomingMessage | None:
        """转换单条原始帧；返回 None 表示这条帧不需要处理（自己发的/已读/陌生人等）。"""
        if not isinstance(raw, dict):
            return None
        if raw.get("observable_only"):
            return None
        msg_type = _as_int(raw.get("message_type"), 0)
        if msg_type in SKIP_TYPES:
            return None
        if raw.get("stranger"):
            # 陌生人私信：2.0 默认不转发（参考 douyin-im 的陌生人收件箱区分）
            return None

        self_uid = self.self_uid
        sender = raw.get("sender")
        if is_outgoing(sender, self_uid):
            return None

        conversation_id = str(raw.get("conversation_id") or "").strip()
        if not conversation_id:
            return None

        content = _normalize_content(raw.get("content"))
        content_text = raw.get("content_text")
        if isinstance(content_text, (bytes, bytearray)):
            content_text = bytes(content_text).decode("utf-8", errors="replace")
        content_text = str(content_text or "")

        ext = raw.get("ext") if isinstance(raw.get("ext"), dict) else {}
        share_item_id = str(
            raw.get("share_item_id")
            or ext.get("a:share_item_id")
            or ext.get("s:share_item_id")
            or content.get("share_item_id")
            or ""
        )

        conv_type, group_id = resolve_conv(conversation_id, raw.get("conversation_type"))
        sender_id = str(sender) if sender not in (None, "") else ""
        sender_sec_uid = str(raw.get("sender_sec_uid") or "")

        # 昵称：消息内容自带的昵称 → 好友/用户资料 → 空（界面显示「未知用户」，不显示 UID）
        sender_name = str(
            content.get("name") or content.get("nick_name") or content.get("nickname") or ""
        )
        if not sender_name:
            sender_name = self._nickname(sender_id, sender_sec_uid)

        if conv_type == 2:
            chat_id = group_id or conversation_id
            source = Source(
                kind="group",
                chat_id=chat_id,
                chat_name=self._chat_name(chat_id, "group"),
                sender_id=sender_id,
                sender_name=sender_name,
            )
        else:
            peer = resolve_peer(conversation_id, self_uid)
            if not peer and sender_id and not is_outgoing(sender_id, self_uid):
                peer = sender_id
            peer = peer or ""
            peer_name = sender_name or self._chat_name(peer, "private")
            source = Source(
                kind="private",
                chat_id=peer,
                chat_name=peer_name,
                sender_id=peer or sender_id,
                sender_name=peer_name,
            )

        kind, text, title, link, media = self._classify(
            msg_type, content, content_text, share_item_id
        )
        if kind == "other":
            logger.debug("未识别的抖音消息类型 %s，已降级为 other", msg_type)

        return IncomingMessage(
            id=message_id_of(raw, conversation_id),
            source=source,
            kind=kind,
            text=text,
            title=title,
            link=link,
            media=media,
            ts=_timestamp_of(raw),
            recovered=bool(recovered),
        )

    @staticmethod
    def _classify(
        msg_type: int, content: dict, content_text: str = "", share_item_id: str = ""
    ) -> tuple[str, str, str, str, list[Media]]:
        """返回 (kind, text, title, link, media)。"""
        if msg_type == 7:  # 文本
            text = content.get("text")
            if text is None and content_text and not content_text.lstrip().startswith("{"):
                text = content_text
            return "text", str(text or ""), "", "", []

        if msg_type == 27:  # 图片
            resource = content.get("resource_url")
            if not isinstance(resource, dict):
                resource = {}
            url = resource.get("origin_url_list") or resource.get("url_list") or []
            if not isinstance(url, list):
                url = [url]
            media = [Media(type="image", url=str(u)) for u in url if u]
            return "image", "", "", "", media

        if msg_type == 5:  # 表情
            u = _first_url(content.get("url") or content)
            media = [Media(type="emoji", url=u)] if u else []
            return "emoji", "", "", "", media

        if msg_type == 17:  # 语音
            u = _first_url(content.get("resource_url") or content)
            media = [Media(type="voice", url=u)] if u else []
            return "voice", "", "", "", media

        if msg_type in VIDEO_CARD_TYPES:  # 分享视频卡片
            item_id = str(
                content.get("itemId") or content.get("item_id") or share_item_id or ""
            )
            title = str(
                content.get("content_title")
                or content.get("title")
                or content.get("desc")
                or "抖音视频"
            )
            link = f"https://www.douyin.com/video/{item_id}" if item_id else ""
            cover = content.get("cover_url")
            if isinstance(cover, dict):
                cover = _first_url(cover)
            elif not isinstance(cover, str):
                cover = None
            cover = cover or content.get("coverUrl") or ""
            media = [Media(type="image", url=str(cover))] if cover else []
            text = str(content.get("desc") or title)
            return "video_card", text, title, link, media

        if msg_type in ALBUM_SHARE_TYPES:  # 图集分享 / 新版作品分享
            if not share_item_id:
                text = str(content.get("text") or content.get("desc") or "")
                return "other", text, "", "", []
            title = str(
                content.get("content_title")
                or content.get("title")
                or content.get("desc")
                or ""
            )
            link = f"https://www.douyin.com/note/{share_item_id}"
            text = str(content.get("desc") or title)
            return "image", text, title, link, []

        # 未知类型：尽量保留能读到的文字，其余忽略
        text = str(content.get("text") or "")
        if not text and content_text and not content_text.lstrip().startswith("{"):
            text = content_text
        return "other", text, "", "", []


__all__ = [
    "ALBUM_SHARE_TYPES",
    "SKIP_TYPES",
    "VIDEO_CARD_TYPES",
    "MessageConverter",
    "message_id_of",
]

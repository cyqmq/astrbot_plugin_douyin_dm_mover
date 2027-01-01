"""抖音 Desktop IM HTTP protobuf 客户端（cmd=203 / 301 / 2006）。

协议来源：zhinjs/douyin-im（MIT，Copyright (c) 2025-2026 Zhin.js contributors）
的 src/services/im/{inbox,transport,codec,desktop}.ts。

- cmd=203 `/v2/message/get_by_user_init`  会话列表 + 最近消息（游标初始化/补拉入口）
- cmd=301 `/v1/message/get_by_conversation` 单会话历史消息（每页 1..50）
- cmd=2006 `/v1/conversation/list` 会话列表（群聊元数据）
"""
from __future__ import annotations

import hashlib
import threading
from typing import Any

from .frontier import (
    ACCESS,
    BIZ,
    BUILD_NUMBER,
    DESKTOP_PC_UA,
    INBOX_TYPE,
    SDK_VERSION,
    build_im_http_url,
    decode_conversation,
    decode_message_body,
    desktop_platform,
)
from .vendored.proto import (
    decode_fields,
    decode_response,
    enc_msg_field,
    enc_str_field,
    enc_varint_field,
    encode_request,
    field_int,
    field_list,
    field_sub,
)

EP_LIST_THREADS = "/v2/message/get_by_user_init"
EP_GET_MESSAGES = "/v1/message/get_by_conversation"
EP_CONVERSATION_LIST = "/v1/conversation/list"


class ImHttpError(RuntimeError):
    """HTTP protobuf 调用失败（network / http / decode / status）。"""

    def __init__(self, stage: str, cmd: int, endpoint: str, message: str):
        super().__init__(message)
        self.stage = stage
        self.cmd = cmd
        self.endpoint = endpoint


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def _cursor_str(value: Any) -> str:
    s = str(value if value is not None else "0")
    return s if s.isdigit() else "0"


def _page_size(value: Any, fallback: int = 50) -> int:
    count = fallback if value is None else _int(value, fallback)
    return max(1, min(50, count))


def _decode_repeated_messages(body_fields: dict[int, list[Any]], num: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in field_list(body_fields, num):
        if not isinstance(raw, (bytes, bytearray)):
            continue
        try:
            out.append(decode_message_body(decode_fields(bytes(raw))))
        except Exception:
            continue
    return out


def _decode_repeated_conversations(body_fields: dict[int, list[Any]], num: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in field_list(body_fields, num):
        if not isinstance(raw, (bytes, bytearray)):
            continue
        try:
            out.append(decode_conversation(decode_fields(bytes(raw))))
        except Exception:
            continue
    return out


def _dedupe_threads(threads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for thread in threads:
        tid = str(thread.get("conversation_id") or "")
        if not tid:
            continue
        prev = by_id.get(tid)
        if prev is None:
            by_id[tid] = thread
            continue
        prev_ts = _int((prev.get("last_message") or {}).get("create_time"), 0)
        new_ts = _int((thread.get("last_message") or {}).get("create_time"), 0)
        if new_ts >= prev_ts:
            by_id[tid] = thread
    return list(by_id.values())


def build_threads(
    messages: list[dict[str, Any]], conversations: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """按 zhin-im mapProtoConversationMeta 规则合并消息与会话元数据。"""
    last_by_conv: dict[str, dict[str, Any]] = {}
    for msg in messages:
        cid = str(msg.get("conversation_id") or "")
        if not cid:
            continue
        prev = last_by_conv.get(cid)
        if prev is None or _int(msg.get("create_time"), 0) >= _int(prev.get("create_time"), 0):
            last_by_conv[cid] = msg

    threads: list[dict[str, Any]] = []
    if conversations:
        for conv in conversations:
            tid = str(conv.get("conversation_id") or "")
            if not tid:
                continue
            last = last_by_conv.get(tid)
            threads.append(
                {
                    "conversation_id": tid,
                    "conversation_short_id": str(conv.get("conversation_short_id") or ""),
                    "conversation_type": _int(conv.get("conversation_type"), 1) or 1,
                    "inbox_type": _int(conv.get("inbox_type"), 0),
                    "name": conv.get("name") or "",
                    "avatar": conv.get("avatar") or "",
                    "badge_count": _int(conv.get("badge_count"), 0),
                    "members": conv.get("members") or [],
                    "last_message": last,
                    "is_stranger": (conv.get("core_ext") or {}).get("s:is_stranger") == "true",
                }
            )
        return _dedupe_threads(threads)

    for cid, msg in last_by_conv.items():
        ctype = _int(msg.get("conversation_type"), 0)
        if ctype not in (1, 2):
            ctype = 2 if cid.isdigit() else 1
        ext = msg.get("ext") or {}
        threads.append(
            {
                "conversation_id": cid,
                "conversation_short_id": str(msg.get("conversation_short_id") or ""),
                "conversation_type": ctype,
                "inbox_type": 0,
                "name": "",
                "avatar": "",
                "badge_count": 0,
                "members": [],
                "last_message": msg,
                "is_stranger": ext.get("s:is_stranger") == "true",
            }
        )
    return _dedupe_threads(threads)


class ImHttpClient:
    """Desktop Cookie HTTP protobuf 客户端。"""

    def __init__(
        self,
        http,
        device_id: str,
        *,
        install_id: str | None = None,
        user_agent: str | None = None,
        timeout: float = 20.0,
        platform: str | None = None,
    ):
        self.http = http
        self.device_id = str(device_id)
        self.install_id = install_id
        self.user_agent = user_agent or DESKTOP_PC_UA
        self.timeout = float(timeout or 20.0)
        self.platform = platform or desktop_platform()
        self._seq = 0
        self._lock = threading.Lock()

    def _next_seq(self) -> int:
        with self._lock:
            self._seq += 1
            return self._seq

    def _send(
        self,
        *,
        cmd: int,
        endpoint: str,
        body_field: int,
        body_payload: bytes,
        inbox_type: int,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        request_body = enc_msg_field(body_field, body_payload)
        payload = encode_request(
            cmd=cmd,
            body=request_body,
            sequence_id=self._next_seq(),
            sdk_version=SDK_VERSION,
            token="",
            refer=3,
            inbox_type=inbox_type,
            build_number=BUILD_NUMBER,
            device_id=self.device_id,
            device_platform=self.platform,
            version_code=SDK_VERSION,
            headers={},
            auth_type=1,
            biz=BIZ,
            access=ACCESS,
        )
        url = build_im_http_url(endpoint, self.device_id, install_id=self.install_id)
        headers = {
            "Content-Type": "application/x-protobuf",
            "Accept": "x-protobuf",
            "User-Agent": self.user_agent,
            "Referer": "https://imdesktop.douyin.com",
            "x-ss-stub": hashlib.md5(payload).hexdigest(),
        }
        try:
            resp = self.http.request_raw(
                url,
                method="POST",
                headers=headers,
                body=payload,
                timeout=timeout or self.timeout,
            )
        except Exception as e:
            raise ImHttpError(
                "network", cmd, endpoint, f"IM Cookie network failed cmd={cmd} {endpoint}: {e}"
            ) from e
        if not getattr(resp, "ok", False):
            raise ImHttpError(
                "http",
                cmd,
                endpoint,
                f"IM Cookie HTTP {getattr(resp, 'status_code', '?')} {endpoint}",
            )
        try:
            return decode_response(resp.content)
        except Exception as e:
            raise ImHttpError(
                "decode",
                cmd,
                endpoint,
                f"IM Cookie response decode failed cmd={cmd} {endpoint}: {e}",
            ) from e

    # ---- cmd=203 ----
    def list_threads(
        self,
        *,
        count: int = 50,
        cursor: str | int = "0",
        inbox_type: int = INBOX_TYPE,
    ) -> dict[str, Any]:
        body = enc_varint_field(1, _int(_cursor_str(cursor), 0))
        decoded = self._send(
            cmd=203,
            endpoint=EP_LIST_THREADS,
            body_field=203,
            body_payload=body,
            inbox_type=inbox_type,
        )
        status_code = _int(decoded.get("status_code"), 0)
        status_msg = str(decoded.get("error_desc") or "")
        if status_code != 0:
            return {
                "status_code": status_code,
                "status_msg": status_msg,
                "has_more": False,
                "cursor": "0",
                "threads": [],
                "conversations": [],
                "messages": [],
            }
        body_fields = decoded.get("body") or {}
        inbox = field_sub(body_fields, 203)
        if not inbox:
            return {
                "status_code": -3,
                "status_msg": "IM response missing messagesPerUserInitV2Body",
                "has_more": False,
                "cursor": "0",
                "threads": [],
                "conversations": [],
                "messages": [],
            }
        messages = _decode_repeated_messages(inbox, 1)
        conversations = _decode_repeated_conversations(inbox, 2)
        threads = build_threads(messages, conversations)
        return {
            "status_code": 0,
            "status_msg": status_msg,
            "has_more": _int(field_int(inbox, 5), 0) > 0,
            "cursor": _cursor_str(field_int(inbox, 4)),
            "per_user_cursor": _cursor_str(field_int(inbox, 3)),
            "threads": threads,
            "conversations": conversations,
            "messages": messages,
        }

    # ---- cmd=301 ----
    def get_messages(
        self,
        thread_id: str,
        *,
        conversation_type: int | None = None,
        conversation_short_id: str | int | None = None,
        direction: str = "older",
        cursor: str | int | None = None,
        count: int = 50,
        inbox_type: int = 0,
        include_current: bool = False,
    ) -> dict[str, Any]:
        cid = str(thread_id or "")
        ctype = (
            _int(conversation_type, 0)
            if conversation_type not in (None, "")
            else (2 if cid.isdigit() else 1)
        )
        if ctype not in (1, 2):
            ctype = 2 if cid.isdigit() else 1
        short_id = (
            _int(conversation_short_id, 0)
            if conversation_short_id not in (None, "")
            else (_int(cid, 0) if cid.isdigit() else 0)
        )
        dir_val = 1 if direction == "older" else 2
        limit = _page_size(count, 50)
        anchor = _int(_cursor_str(cursor), 0) if cursor is not None else 0
        body = (
            enc_str_field(1, cid)
            + enc_varint_field(2, ctype)
            + enc_varint_field(3, short_id)
            + enc_varint_field(4, dir_val)
            + enc_varint_field(5, anchor)
            + enc_varint_field(6, limit)
        )
        decoded = self._send(
            cmd=301,
            endpoint=EP_GET_MESSAGES,
            body_field=301,
            body_payload=body,
            inbox_type=inbox_type,
        )
        status_code = _int(decoded.get("status_code"), 0)
        status_msg = str(decoded.get("error_desc") or "")
        if status_code != 0:
            return {
                "status_code": status_code,
                "status_msg": status_msg,
                "messages": [],
                "cursor": "0",
                "has_more": False,
                "direction": direction,
            }
        body_fields = decoded.get("body") or {}
        cm = field_sub(body_fields, 301)
        if not cm:
            return {
                "status_code": -3,
                "status_msg": "IM response missing messagesInConversationBody",
                "messages": [],
                "cursor": "0",
                "has_more": False,
                "direction": direction,
            }
        messages = _decode_repeated_messages(cm, 1)
        if not include_current and cursor is not None:
            anchor_s = _cursor_str(cursor)
            messages = [
                m
                for m in messages
                if str(m.get("index_in_conversation_v2") or "") != anchor_s
                and str(m.get("index_in_conversation") or "") != anchor_s
            ]
        return {
            "status_code": 0,
            "status_msg": status_msg,
            "messages": messages,
            "cursor": _cursor_str(field_int(cm, 2)),
            "has_more": bool(field_int(cm, 3)),
            "direction": direction,
        }

    # ---- cmd=2006 ----
    def list_conversations(
        self, *, count: int = 20, cursor: str | int = "0"
    ) -> dict[str, Any]:
        body = (
            enc_varint_field(1, 1)  # sort_type=1
            + enc_varint_field(2, _int(_cursor_str(cursor), 0))
            + enc_varint_field(3, 2)  # con_type=2（群聊/会话）
            + enc_varint_field(4, max(1, min(50, _int(count, 20))))
        )
        decoded = self._send(
            cmd=2006,
            endpoint=EP_CONVERSATION_LIST,
            body_field=2006,
            body_payload=body,
            inbox_type=0,
        )
        status_code = _int(decoded.get("status_code"), 0)
        status_msg = str(decoded.get("error_desc") or "")
        if status_code != 0:
            return {
                "status_code": status_code,
                "status_msg": status_msg,
                "conversations": [],
                "has_more": False,
                "cursor": "0",
            }
        body_fields = decoded.get("body") or {}
        resp = field_sub(body_fields, 2006)
        if not resp:
            return {
                "status_code": -3,
                "status_msg": "IM response missing getConversationListBody",
                "conversations": [],
                "has_more": False,
                "cursor": "0",
            }
        conversations = _decode_repeated_conversations(resp, 1)
        return {
            "status_code": 0,
            "status_msg": status_msg,
            "conversations": conversations,
            "has_more": bool(field_int(resp, 2)),
            "cursor": _cursor_str(field_int(resp, 3)),
        }


__all__ = [
    "EP_CONVERSATION_LIST",
    "EP_GET_MESSAGES",
    "EP_LIST_THREADS",
    "ImHttpClient",
    "ImHttpError",
    "build_threads",
]

"""抖音 Desktop Frontier 接收协议（Python 移植版）。

协议来源：zhinjs/douyin-im（MIT，Copyright (c) 2025-2026 Zhin.js contributors）
的 src/services/im/{desktop,credentials,frame,frontier-cursors,ws-client,lz4}.ts。
本模块只保留 AstrBot 插件私信接收所需子集：Desktop 身份、Frontier URL、LZ4 帧、
QoS ACK、游标持久化、push 解析与阻塞式 WebSocket 接收器。

与旧 Web 接收端（vendored/receiver.py）保持构造/回调契约兼容：
- 回调 on_raw_message(dict) / on_status(kind, detail) / on_frame()
- auto_reconnect 属性可被外部置 False（登录态失效时停止重连）
- 旧 Web 端点已下线，本模块默认走 Desktop Frontier（pbbp2）。
"""
from __future__ import annotations

import hashlib
import json
import os
import platform as _platform
import re
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

from websocket import ABNF, WebSocketApp

from .proto import (
    Frame,
    decode_fields,
    decode_response,
    encode_frame,
    encode_frontier_ack,
    field_int,
    field_list,
    field_map_bytes,
    field_map_str,
    field_str,
    field_sub,
)

# ---- Desktop IM 身份（Douyin Chat 1.2.1） ----
APP_ID = 339757
APP_NAME = "aweme_im_desktop"
SDK_VERSION = "1.2.1"
BUILD_NUMBER = "eb11b84dd0eb26ae22321b53426d3f976b920862"
API_URL = "https://imapi3-normal.zijieapi.com"
FRONTIER_URL = "wss://frontier100-normal.zijieapi.com/ws/v2"
APP_KEY = "e0f82475ab9dbf5717d18b4a9c0d7fd0"
FP_ID = 89
ACCESS = "cpp_sdk"
BIZ = "douyin_im_pc"
INBOX_TYPE = 1
SERVICE = 1
METHOD = 1
FRONTIER_ACCESS_SALT = "f8a69f1719916z"

DESKTOP_PC_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) douyinim/1.2.1 Chrome/130.0.6723.58 "
    "Electron/33.2.0 Safari/537.36"
)
FRONTIER_ORIGIN = "https://imdesktop.douyin.com"
FRONTIER_REFERER = "https://imdesktop.douyin.com/"

RECONNECT_BACKOFF_START = 1.0
RECONNECT_BACKOFF_MAX = 30.0
HEARTBEAT_INTERVAL = 15.0

# 旧 Web 接收端常量保留导出，兼容外部引用
APP_KEY_LEGACY = APP_KEY
FP_ID_LEGACY = FP_ID

_GROUP_CONV_RE = re.compile(r"^\d+$")


def desktop_platform() -> str:
    """Desktop SDK 的 device_platform 取值：win32 → windows，其余 → mac。"""
    return "windows" if _platform.system().lower() == "windows" else "mac"


def compute_access_key(fp_id: int | str, app_key: str, device_id: str) -> str:
    return hashlib.md5(
        f"{fp_id}{app_key}{device_id}{FRONTIER_ACCESS_SALT}".encode()
    ).hexdigest()


def _device_arch() -> str:
    """process.arch 近似值：x64 / arm64。"""
    machine = (_platform.machine() or "").lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if machine in ("x86_64", "amd64", "x64"):
        return "x64"
    return "x64"


def desktop_im_query(device_id: str, *, platform: str | None = None) -> dict[str, str]:
    """Native ImOption.queryMap（Frontier URL / HTTP 共用）。"""
    plat = platform or desktop_platform()
    os_version = (_platform.release() or "").strip() or "10.0.0"
    return {
        "aid": str(APP_ID),
        "app_name": APP_NAME,
        "did": str(device_id),
        "device_id": str(device_id),
        "iid": "0",
        "channel": "20002" if _platform.system().lower() == "darwin" else "0",
        "os_version": os_version,
        "version_code": SDK_VERSION,
        "version_name": SDK_VERSION,
        "device_platform": plat,
        "device_type": _device_arch(),
        "device_brand": "",
    }


def build_frontier_ws_url(
    device_id: str, *, install_id: str | None = None, platform: str | None = None
) -> str:
    """拼装 Frontier WebSocket URL（与 zhin-im buildFrontierWsUrl 一致）。"""
    plat = platform or desktop_platform()
    query: dict[str, str] = {
        "device_platform": plat,
        "version_code": SDK_VERSION,
        "access_key": compute_access_key(FP_ID, APP_KEY, str(device_id)),
        "fpid": str(FP_ID),
        "aid": str(APP_ID),
        "device_id": str(device_id),
        "xsack": "1",
        "xaack": "1",
        "xsqos": "1",
        "qos_level": "2",
        "qos_sdk_version": "2",
    }
    query.update(desktop_im_query(device_id, platform=plat))
    query["iid"] = str(install_id) if install_id is not None else "0"
    return f"{FRONTIER_URL}?{urlencode(query)}"


def build_im_http_url(endpoint: str, device_id: str, *, install_id: str | None = None) -> str:
    """HTTP protobuf 接口 URL（query 为 desktopImQuery + iid）。"""
    query = desktop_im_query(device_id)
    if install_id is not None:
        query["iid"] = str(install_id)
    return f"{API_URL}{endpoint}?{urlencode(query)}"


# ---- Frontier Cursor 编解码 ----
# 记录格式：reserved(1) + uint32 BE service + uint8 nameLen + name(UTF-8) + uint64 BE value


def encode_cursors(cursors: list[dict[str, Any]]) -> bytes:
    out = bytearray()
    for cursor in cursors:
        name = str(cursor.get("name") or "").encode("utf-8")
        if not name or len(name) > 255:
            raise ValueError("Invalid Frontier cursor name length")
        service = int(cursor.get("service") or 0)
        if service < 0 or service > 0xFFFFFFFF:
            raise ValueError("Invalid Frontier cursor service")
        value = str(cursor.get("value") or "")
        if not value.isdigit():
            raise ValueError("Invalid Frontier cursor value")
        num = int(value)
        if num > 0xFFFFFFFFFFFFFFFF:
            raise ValueError("Invalid Frontier cursor value")
        out.append(0)
        out += service.to_bytes(4, "big")
        out.append(len(name))
        out += name
        out += num.to_bytes(8, "big")
    return bytes(out)


def decode_cursors(payload: bytes) -> list[dict[str, Any]]:
    data = bytes(payload or b"")
    cursors: list[dict[str, Any]] = []
    offset = 0
    while offset < len(data):
        if len(data) - offset < 14:
            raise ValueError("Truncated Frontier cursor record")
        name_len = data[offset + 5]
        end = offset + 14 + name_len
        if not name_len or end > len(data):
            raise ValueError("Truncated Frontier cursor name")
        try:
            name = data[offset + 6 : offset + 6 + name_len].decode("utf-8")
        except UnicodeDecodeError as e:
            raise ValueError("Invalid Frontier cursor name") from e
        service = int.from_bytes(data[offset + 1 : offset + 5], "big")
        value = int.from_bytes(data[offset + 6 + name_len : end], "big")
        cursors.append({"service": service, "name": name, "value": str(value)})
        offset = end
    return cursors


class JsonCursorStore:
    """账号/设备级 Frontier 游标持久化（JSON 文件，原子写）。"""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, list[dict[str, Any]]] = {}
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self._data = {
                    str(k): list(v)
                    for k, v in data.items()
                    if isinstance(v, list)
                }
        except Exception:
            self._data = {}

    def get_frontier_cursors(self, namespace: str) -> list[dict[str, Any]] | None:
        with self._lock:
            value = self._data.get(namespace)
            return list(value) if value is not None else None

    def set_frontier_cursors(self, namespace: str, cursors: list[dict[str, Any]]) -> None:
        with self._lock:
            self._data[namespace] = list(cursors)
            try:
                os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
                tmp = f"{self.path}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self._data, f, ensure_ascii=False)
                os.replace(tmp, self.path)
            except Exception:
                pass


class FrontierCursors:
    """Frontier 游标控制帧（frame_type 16/32）与 QoS2 消息去重。"""

    def __init__(self, device_id: str, store: JsonCursorStore | None = None):
        self.device_id = str(device_id)
        self.store = store
        self._files: dict[str, list[dict[str, Any]]] = {}
        self._seq = 0
        self.file_name: str | None = None
        self._lock = threading.Lock()

    @staticmethod
    def _namespace(device_id: str, file_name: str) -> str:
        return json.dumps([str(device_id), file_name], ensure_ascii=False)

    def _get_file(self, namespace: str) -> list[dict[str, Any]]:
        cached = self._files.get(namespace)
        if cached is not None:
            return cached
        loaded = self.store.get_frontier_cursors(namespace) if self.store else None
        cursors = list(loaded or [])
        self._files[namespace] = cursors
        return cursors

    def control(self, frame: Frame) -> tuple[bool, bytes | None]:
        """处理游标控制帧；返回 (handled, reply_bytes)。"""
        if frame.frame_type not in (16, 32):
            return False, None
        file_name = frame.header("cursor_file_name")
        if not file_name:
            raise ValueError("Frontier cursor control missing file name")
        namespace = self._namespace(self.device_id, file_name)
        with self._lock:
            cursors = self._get_file(namespace)
            if frame.frame_type == 32:
                # 整批校验通过后才合并/持久化
                incoming = decode_cursors(frame.payload)
                merged = {c["name"]: c for c in cursors}
                for cursor in incoming:
                    merged[cursor["name"]] = cursor
                self._save(namespace, list(merged.values()))
                self.file_name = file_name
                return True, None
            self.file_name = file_name
            self._files[namespace] = cursors
            self._seq += 1
            reply = encode_frame(
                service=9000,
                method=5,
                frame_type=32,
                seqid=self._seq,
                logid=int(time.time() * 1000),
                payload_type="",
                headers=[
                    (
                        "cursor_file_name",
                        file_name if cursors else "FILE_NOT_EXIST",
                    )
                ],
                payload=encode_cursors(cursors) if cursors else b"",
            )
            return True, reply

    def _save(self, namespace: str, cursors: list[dict[str, Any]]) -> None:
        if self.store:
            self.store.set_frontier_cursors(namespace, cursors)
        self._files[namespace] = cursors

    def _message_cursor(self, frame: Frame) -> dict[str, Any] | None:
        if frame.header("x-msg-qos") != "2":
            return None
        name = frame.header("x-msg-cursor_name")
        value = frame.header("x-msg-cursor_value")
        if not name or not value or not value.isdigit() or int(value) > 0xFFFFFFFFFFFFFFFF:
            raise ValueError("Invalid Frontier message cursor")
        return {"service": frame.service, "name": name, "value": str(int(value))}

    def is_duplicate(self, frame: Frame) -> bool:
        with self._lock:
            cursor = self._message_cursor(frame)
            if not cursor or not self.file_name:
                return False
            namespace = self._namespace(self.device_id, self.file_name)
            current = next(
                (c for c in self._get_file(namespace) if c["name"] == cursor["name"]),
                None,
            )
            return current is not None and int(current["value"]) >= int(cursor["value"])

    def commit(self, frame: Frame) -> None:
        with self._lock:
            cursor = self._message_cursor(frame)
            if not cursor or not self.file_name:
                return
            namespace = self._namespace(self.device_id, self.file_name)
            merged = {c["name"]: c for c in self._get_file(namespace)}
            previous = merged.get(cursor["name"])
            if previous and int(previous["value"]) >= int(cursor["value"]):
                return
            merged[cursor["name"]] = cursor
            self._save(namespace, list(merged.values()))

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            count = 0
            if self.file_name:
                namespace = self._namespace(self.device_id, self.file_name)
                count = len(self._get_file(namespace))
            return {
                "file_name": self.file_name,
                "count": count,
                "persisted": bool(self.store),
            }


# ---- 消息 / 会话 protobuf 解码 ----

def _u64_str(value: Any) -> str:
    """int64 字段转十进制字符串（varint 无符号存储；负值按 64 位补码还原）。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return ""
    if n >= 1 << 63:
        n -= 1 << 64
    return str(n)


def _opt_u64(fields: dict[int, list[Any]], num: int) -> str:
    """可选 int64 字段：未出现返回空串（避免缺失字段被当成 \"0\" 参与游标比较）。"""
    if num not in fields:
        return ""
    return _u64_str(field_int(fields, num))


def decode_message_body(fields: dict[int, list[Any]]) -> dict[str, Any]:
    """MessageBody → dict（字段名与 im.proto 一致，int64 保留十进制字符串）。"""
    content_raw = field(fields, 8)
    content_text = ""
    if isinstance(content_raw, (bytes, bytearray)):
        content_text = bytes(content_raw).decode("utf-8", errors="replace")
    elif isinstance(content_raw, str):
        content_text = content_raw

    prop_lists = field_map_bytes(fields, 15)
    property_list: dict[str, list[dict[str, Any]]] = {}
    for key, raw in prop_lists.items():
        try:
            pl_fields = decode_fields(raw)
        except Exception:
            continue
        items: list[dict[str, Any]] = []
        for item_raw in field_list(pl_fields, 1):
            if not isinstance(item_raw, (bytes, bytearray)):
                continue
            try:
                itf = decode_fields(bytes(item_raw))
            except Exception:
                continue
            items.append(
                {
                    "uid": _opt_u64(itf, 1),
                    "sec_uid": field_str(itf, 2),
                    "create_time": _opt_u64(itf, 3),
                    "idempotent_id": field_str(itf, 4),
                    "value": field_str(itf, 5),
                }
            )
        property_list[key] = items

    ref_fields = field_sub(fields, 18)
    reference_info: dict[str, Any] | None = None
    if ref_fields:
        ref_id = _u64_str(field_int(ref_fields, 1))
        hint = field_str(ref_fields, 2)
        if ref_id and ref_id != "0" and hint:
            reference_info = {
                "referenced_message_id": ref_id,
                "hint": hint,
                "ref_message_type": field_int(ref_fields, 3),
                "referenced_message_status": field_int(ref_fields, 4),
                "root_message_id": _u64_str(field_int(ref_fields, 5)),
                "root_message_conv_index": _u64_str(field_int(ref_fields, 6)),
            }

    return {
        "conversation_id": field_str(fields, 1),
        "conversation_type": field_int(fields, 2),
        "server_message_id": _opt_u64(fields, 3),
        "index_in_conversation": _opt_u64(fields, 4),
        "conversation_short_id": _opt_u64(fields, 5),
        "message_type": field_int(fields, 6),
        "sender": _opt_u64(fields, 7),
        "content": content_text,
        "ext": field_map_str(fields, 9),
        "create_time": _opt_u64(fields, 10),
        "version": _opt_u64(fields, 11),
        "status": field_int(fields, 12),
        "order_in_conversation": _opt_u64(fields, 13),
        "sec_sender": field_str(fields, 14),
        "property_list": property_list,
        "user_profile": field_map_str(fields, 16),
        "index_in_conversation_v2": _opt_u64(fields, 17),
        "reference_info": reference_info,
        "index_in_conversation_v1": _opt_u64(fields, 19),
    }


def field(fields: dict[int, list[Any]], num: int) -> Any:
    vals = fields.get(num)
    if not vals:
        return None
    return vals[0]


def decode_participant(fields: dict[int, list[Any]]) -> dict[str, Any]:
    return {
        "uid": _opt_u64(fields, 1),
        "sort_order": _opt_u64(fields, 2),
        "role": field_int(fields, 3),
        "alias": field_str(fields, 4),
        "sec_uid": field_str(fields, 5),
    }


def decode_conversation(fields: dict[int, list[Any]]) -> dict[str, Any]:
    """ConversationInfoV2 → dict（群名/头像/成员/未读等）。"""
    core = field_sub(fields, 50)
    setting = field_sub(fields, 51)
    participants_page = field_sub(fields, 6)
    members: list[dict[str, Any]] = []
    for raw in field_list(participants_page, 1):
        if isinstance(raw, (bytes, bytearray)):
            try:
                members.append(decode_participant(decode_fields(bytes(raw))))
            except Exception:
                continue
    user_info = field_sub(fields, 20)
    bots: list[dict[str, Any]] = []
    for raw in field_list(fields, 60):
        if isinstance(raw, (bytes, bytearray)):
            try:
                bf = decode_fields(bytes(raw))
                bots.append(
                    {
                        "uid": _opt_u64(bf, 1),
                        "sec_uid": field_str(bf, 2),
                    }
                )
            except Exception:
                continue
    return {
        "conversation_id": field_str(fields, 1),
        "conversation_short_id": _opt_u64(fields, 2),
        "conversation_type": field_int(fields, 3),
        "ticket": field_str(fields, 4),
        "participants_count": field_int(fields, 7),
        "is_participant": bool(field_int(fields, 8)),
        "inbox_type": field_int(fields, 9),
        "badge_count": field_int(fields, 10),
        "members": members,
        "user_info": decode_participant(user_info) if user_info else None,
        "name": field_str(core, 5),
        "description": field_str(core, 6),
        "avatar": field_str(core, 7),
        "notice": field_str(core, 9),
        "owner": _opt_u64(core, 12),
        "owner_sec_uid": field_str(core, 13),
        "core_ext": field_map_str(core, 11),
        "inbox_type_core": field_int(core, 8),
        "setting_ext": field_map_str(setting, 9),
        "mute": field_int(setting, 6),
        "stick_on_top": field_int(setting, 7),
        "favorite": field_int(setting, 11),
        "read_index": _opt_u64(setting, 5),
        "read_index_v2": _opt_u64(setting, 14),
        "min_index": _opt_u64(setting, 4),
        "min_index_v2": _opt_u64(setting, 15),
        "setting_version": _opt_u64(setting, 10),
        "bots": bots,
    }


def _parse_content_json(content_text: str) -> dict[str, Any]:
    if not content_text:
        return {}
    try:
        parsed = json.loads(content_text)
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _extract_share_item_id(ext: dict[str, str], content: dict[str, Any]) -> str:
    for key in ("a:share_item_id", "s:share_item_id", "share_item_id"):
        val = ext.get(key)
        if val:
            return str(val)
    val = content.get("share_item_id")
    if val:
        return str(val)
    return ""


def _infer_conversation_type(conversation_id: str, declared: Any) -> int:
    try:
        ctype = int(declared or 0)
    except (TypeError, ValueError):
        ctype = 0
    if ctype in (1, 2):
        return ctype
    return 2 if _GROUP_CONV_RE.fullmatch(conversation_id or "") else 1


def message_raw(
    msg: dict[str, Any],
    *,
    cmd: int = 0,
    conversation_id: str | None = None,
    conversation_type: Any = None,
    conversation_short_id: Any = None,
    reference_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把规范化消息 dict 转成 converter 消费的 raw dict（兼容旧字段 + 新元数据）。"""
    content_text = msg.get("content") or ""
    if isinstance(content_text, (bytes, bytearray)):
        content_text = bytes(content_text).decode("utf-8", errors="replace")
    content_json = _parse_content_json(str(content_text))
    ext = dict(msg.get("ext") or {})
    cid = str(conversation_id or msg.get("conversation_id") or "")
    ctype = _infer_conversation_type(
        cid,
        conversation_type
        if conversation_type not in (None, 0, "0")
        else msg.get("conversation_type"),
    )
    short_id = conversation_short_id or msg.get("conversation_short_id") or ""
    sender_raw = str(msg.get("sender") or "")
    sender_int: int | None
    try:
        sender_int = int(sender_raw) if sender_raw not in ("", "0") else 0
    except ValueError:
        sender_int = None
    msg_type = int(msg.get("message_type") or 0)
    server_id = str(msg.get("server_message_id") or "")
    index_v1 = str(msg.get("index_in_conversation") or "")
    index_v2 = str(msg.get("index_in_conversation_v2") or "")
    ref = reference_info if reference_info is not None else msg.get("reference_info")
    return {
        "cmd": cmd,
        "message_type": msg_type,
        "sender": sender_int,
        "sender_sec_uid": str(msg.get("sec_sender") or ""),
        "content": content_json,
        "content_text": str(content_text),
        "share_item_id": _extract_share_item_id(ext, content_json),
        "conversation_id": cid,
        "conversation_type": ctype,
        "group_id": cid if ctype == 2 else "",
        "server_message_id": server_id,
        "client_message_id": str(msg.get("client_message_id") or ""),
        "index_in_conversation": index_v1,
        "index_in_conversation_v2": index_v2,
        "conversation_short_id": str(short_id),
        "create_time": str(msg.get("create_time") or ""),
        "version": str(msg.get("version") or ""),
        "status": int(msg.get("status") or 0),
        "order_in_conversation": str(msg.get("order_in_conversation") or ""),
        "ext": ext,
        "property_list": dict(msg.get("property_list") or {}),
        "reference_info": ref,
        "raw": msg,
    }


def push_from_response(cmd: int, resp: dict[str, Any]) -> dict[str, Any] | None:
    """解析 cmd 500/503/504/1099 的 push；返回 raw dict 或 None。

    resp 为 vendored.proto.decode_response 的产物（body 为 ResponseBody 字段表）。
    """
    body = resp.get("body") if isinstance(resp, dict) else None
    if not isinstance(body, dict) or not body:
        return None

    notify_kind = ""
    notify: dict[int, list[Any]] = {}
    for num, name in (
        (500, "new_message"),
        (503, "stranger_new_message"),
        (504, "new_p2p_message"),
    ):
        sub = field_sub(body, num)
        if sub:
            notify_kind = name
            notify = sub
            break

    if notify:
        message_fields: dict[int, list[Any]] = {}
        ref_info: dict[str, Any] | None = None
        if notify_kind == "new_message":
            message_fields = field_sub(notify, 5)
            ref_fields = field_sub(notify, 15)
            if ref_fields:
                rid = _u64_str(field_int(ref_fields, 1))
                hint = field_str(ref_fields, 2)
                if rid and rid != "0" and hint:
                    ref_info = {
                        "referenced_message_id": rid,
                        "hint": hint,
                        "ref_message_type": field_int(ref_fields, 3),
                        "referenced_message_status": field_int(ref_fields, 4),
                        "root_message_id": _u64_str(field_int(ref_fields, 5)),
                        "root_message_conv_index": _u64_str(field_int(ref_fields, 6)),
                    }
            if not message_fields:
                return None
            msg = decode_message_body(message_fields)
            conv_id = field_str(notify, 2) or msg["conversation_id"]
            conv_type = field_int(notify, 3) or msg["conversation_type"]
            # 会话 short id 来自 MessageBody；notify 的 field 7 是 next_cursor，不可混用
            short_id = msg["conversation_short_id"]
            # 兜底：notify 的 index 字段（8=v1, 9=v2；缺失字段返回空串）
            if not msg.get("index_in_conversation"):
                msg["index_in_conversation"] = _opt_u64(notify, 8)
            if not msg.get("index_in_conversation_v2"):
                msg["index_in_conversation_v2"] = _opt_u64(notify, 9)
            return message_raw(
                msg,
                cmd=cmd,
                conversation_id=conv_id,
                conversation_type=conv_type,
                conversation_short_id=short_id,
                reference_info=ref_info or msg.get("reference_info"),
            )
        if notify_kind == "stranger_new_message":
            message_fields = field_sub(notify, 2)
            if not message_fields:
                return None
            msg = decode_message_body(message_fields)
            raw = message_raw(msg, cmd=cmd)
            raw["stranger"] = True  # 陌生人私信：2.0 默认不转发
            return raw
        # 504 NewP2PMessageNotify：通知本身即扁平消息
        msg = {
            "send_type": field_int(notify, 1),
            "sender": _opt_u64(notify, 2),
            "sec_sender": field_str(notify, 3),
            "conversation_id": field_str(notify, 4),
            "conversation_short_id": _opt_u64(notify, 5),
            "conversation_type": field_int(notify, 6),
            "message_type": field_int(notify, 7),
            "content": field_str(notify, 8),
            "ext": field_map_str(notify, 9),
            "create_time": _opt_u64(notify, 10),
            "property_list": {},
            "reference_info": None,
        }
        return message_raw(msg, cmd=cmd)

    # 可识别的 push 但没有可解析消息：保留观测（空 conversationId）
    if cmd in (500, 504, 1099):
        return {
            "cmd": cmd,
            "message_type": 0,
            "sender": None,
            "sender_sec_uid": "",
            "content": {},
            "content_text": "",
            "share_item_id": "",
            "conversation_id": "",
            "conversation_type": 0,
            "group_id": "",
            "server_message_id": "",
            "client_message_id": "",
            "index_in_conversation": "",
            "index_in_conversation_v2": "",
            "conversation_short_id": "",
            "create_time": "",
            "version": "",
            "status": 0,
            "order_in_conversation": "",
            "ext": {},
            "property_list": {},
            "reference_info": None,
            "raw": {},
            "observable_only": True,
        }
    return None


class FrontierReceiver:
    """阻塞式 Desktop Frontier WebSocket 接收端（兼容 DouyinReceiver 构造契约）。"""

    HEARTBEAT_INTERVAL = HEARTBEAT_INTERVAL

    def __init__(
        self,
        sessionid: str = "",
        device_id: str = "",
        cookie_str: str = "",
        ua: str = "",
        on_raw_message: Callable[[dict], None] | None = None,
        on_status: Callable[[str, str], None] | None = None,
        on_frame: Callable[[], None] | None = None,
        auto_reconnect: bool = True,
        *,
        data_dir: str | None = None,
        install_id: str | None = None,
        platform: str | None = None,
        cursor_store: JsonCursorStore | None = None,
        heartbeat_interval: float | None = None,
    ):
        self.sessionid = sessionid
        self.device_id = str(device_id)
        self.cookie_str = cookie_str
        self.ua = ua
        self.on_raw_message = on_raw_message
        self.on_status = on_status
        self.on_frame = on_frame
        self.auto_reconnect = auto_reconnect
        self.install_id = install_id
        self.platform = platform or desktop_platform()
        self.heartbeat_interval = float(heartbeat_interval or HEARTBEAT_INTERVAL)
        self.ws: WebSocketApp | None = None
        self._stopped = False
        self._opened = False
        self._should_reconnect = False
        self._hb_timer: threading.Timer | None = None
        self._hb_stop = threading.Event()
        self._stop_event = threading.Event()
        self._send_lock = threading.Lock()
        self._cursor_store = cursor_store
        if self._cursor_store is None and data_dir:
            self._cursor_store = JsonCursorStore(
                os.path.join(data_dir, "frontier_cursors.json")
            )
        self.cursors = FrontierCursors(self.device_id, self._cursor_store)
        self._stats: dict[str, Any] = {
            "connected": False,
            "opened": False,
            "reconnects": 0,
            "frames_total": 0,
            "frames_decoded": 0,
            "messages": 0,
            "acks_sent": 0,
            "control_frames": 0,
            "duplicates": 0,
            "decode_errors": 0,
            "text_frames": 0,
            "last_frame_ts": None,
            "last_open_ts": None,
            "last_close_ts": None,
            "last_error": "",
            "close_code": None,
            "close_reason": "",
            "attempt": 0,
        }
        self._build_url()

    def _build_url(self) -> None:
        self.url = build_frontier_ws_url(
            self.device_id,
            install_id=self.install_id,
            platform=self.platform,
        )

    def snapshot(self) -> dict[str, Any]:
        snap = dict(self._stats)
        snap["protocol"] = "desktop_frontier"
        snap["url"] = self.url.split("?", 1)[0]
        snap["cursors"] = self.cursors.snapshot()
        return snap

    def _emit(self, kind: str, detail: str = "") -> None:
        if self.on_status:
            try:
                self.on_status(kind, detail)
            except Exception:
                pass

    def _emit_raw(self, raw: dict) -> None:
        if self.on_raw_message:
            try:
                self.on_raw_message(raw)
            except Exception:
                pass

    def _emit_frame(self) -> None:
        if self.on_frame:
            try:
                self.on_frame()
            except Exception:
                pass

    # ---- 心跳 ----
    def _start_heartbeat(self) -> None:
        self._stop_heartbeat()
        self._hb_stop = threading.Event()
        self._schedule_heartbeat()

    def _schedule_heartbeat(self) -> None:
        if self._hb_stop.is_set():
            return
        timer = threading.Timer(self.heartbeat_interval, self._send_heartbeat)
        timer.daemon = True
        self._hb_timer = timer
        timer.start()

    def _send_heartbeat(self) -> None:
        if self._hb_stop.is_set():
            return
        try:
            if self.ws is not None:
                self._send_text("hi")
        except Exception:
            pass
        self._schedule_heartbeat()

    def _stop_heartbeat(self) -> None:
        self._hb_stop.set()
        if self._hb_timer is not None:
            try:
                self._hb_timer.cancel()
            except Exception:
                pass
            self._hb_timer = None

    def _send_text(self, text: str) -> None:
        with self._send_lock:
            if self.ws is not None:
                self.ws.send(text)

    def _send_binary(self, data: bytes) -> None:
        with self._send_lock:
            if self.ws is not None:
                self.ws.send(data, opcode=ABNF.OPCODE_BINARY)

    # ---- WebSocket 回调 ----
    def _on_open(self, ws) -> None:
        self._opened = True
        self._stats["connected"] = True
        self._stats["opened"] = True
        self._stats["last_open_ts"] = time.time()
        self._stats["attempt"] = 0
        self._start_heartbeat()
        self._emit("open", "Frontier WebSocket connection open")

    def _on_message(self, ws, message) -> None:
        try:
            self._handle_frame(message)
        except Exception as e:  # 单帧解析失败不拖垮连接
            self._stats["decode_errors"] += 1
            self._stats["last_error"] = f"frame decode error: {e}"
            self._emit("error", f"frame decode error: {e}")

    def _handle_frame(self, message) -> None:
        self._stats["frames_total"] += 1
        self._stats["last_frame_ts"] = time.time()
        self._emit_frame()
        if isinstance(message, str):
            if message in ("hi", "ok"):
                return
            self._stats["text_frames"] += 1
            self._emit("info", f"text frame: {message[:200]}")
            return
        if not message:
            return
        frame = decode_frame_safe(message)
        self._stats["frames_decoded"] += 1

        # 1) QoS ACK
        ack = encode_frontier_ack(frame)
        if ack:
            self._send_binary(ack)
            self._stats["acks_sent"] += 1

        # 2) 游标控制帧（frame_type 16/32）
        handled, reply = self.cursors.control(frame)
        if handled:
            self._stats["control_frames"] += 1
            if reply:
                self._send_binary(reply)
            return

        # 3) QoS2 游标去重
        if self.cursors.is_duplicate(frame):
            self._stats["duplicates"] += 1
            return

        if frame.payload_type != "pb" or not frame.payload:
            self._emit("info", f"ignored frame type={frame.payload_type or 'none'} len={len(frame.payload)}")
            return

        resp = decode_response(frame.payload)
        push = push_from_response(resp.get("cmd", 0), resp)
        if push is not None:
            if push.get("observable_only"):
                self._emit("info", f"push cmd={push.get('cmd')} without decodable message")
            else:
                self._stats["messages"] += 1
                self._emit_raw(push)
        # 4) 成功解码并同步交给上层后才 commit 游标
        self.cursors.commit(frame)

    def _on_error(self, ws, error) -> None:
        self._stats["connected"] = False
        self._stats["last_error"] = str(error)
        self._stop_heartbeat()
        self._emit("error", str(error))
        if self.auto_reconnect and not self._stopped:
            self._should_reconnect = True

    def _on_close(self, ws, close_status_code, close_msg) -> None:
        self._stats["connected"] = False
        self._stats["last_close_ts"] = time.time()
        self._stats["close_code"] = close_status_code
        self._stats["close_reason"] = str(close_msg or "")
        self._stop_heartbeat()
        self._emit(
            "close",
            f"status_code={close_status_code}, msg={close_msg}",
        )
        if self.auto_reconnect and not self._stopped:
            self._should_reconnect = True

    def _new_ws(self) -> WebSocketApp:
        headers = {
            "Referer": FRONTIER_REFERER,
            "x-support-qos2": "1",
            "x-support-ack": "1",
            "User-Agent": self.ua or DESKTOP_PC_UA,
        }
        return WebSocketApp(
            url=self.url,
            header=headers,
            cookie=self.cookie_str,
            subprotocols=["pbbp2"],
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
        )

    def start_blocking(self) -> None:
        """阻塞运行；断线指数退避重连（1s 起，上限 30s）。"""
        attempt = 0
        while not self._stopped:
            self._should_reconnect = False
            self._opened = False
            self._stats["opened"] = False
            self.ws = self._new_ws()
            try:
                self.ws.run_forever(
                    origin=FRONTIER_ORIGIN,
                    ping_interval=0,
                )
            except KeyboardInterrupt:
                self._close_ws()
                break
            except Exception as e:
                self._stats["last_error"] = f"run_forever: {type(e).__name__}: {e}"
                self._emit("error", f"run_forever: {type(e).__name__}: {e}")
                self._close_ws()
            self._stats["connected"] = False
            if self._stopped or not (self.auto_reconnect and self._should_reconnect):
                break
            if self._opened:
                attempt = 0
            attempt += 1
            self._stats["reconnects"] += 1
            self._stats["attempt"] = attempt
            delay = min(
                RECONNECT_BACKOFF_START * (2 ** max(0, attempt - 1)),
                RECONNECT_BACKOFF_MAX,
            )
            self._emit("reconnect", f"attempt={attempt} {delay:.0f}s backoff")
            if self._stop_event.wait(delay):
                break

    def _close_ws(self) -> None:
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass

    def stop(self) -> None:
        self._stopped = True
        self.auto_reconnect = False
        self._stop_event.set()
        self._stop_heartbeat()
        self._close_ws()


def decode_frame_safe(data: bytes) -> Frame:
    """decode_frame 的显式入口（便于测试 monkeypatch 与错误定位）。"""
    from .proto import decode_frame

    return decode_frame(data)


def receiver_status_view(
    recv_snapshot: dict[str, Any] | None,
    sync_snapshot: dict[str, Any] | None = None,
    *,
    auth_expired: bool = False,
) -> dict[str, Any]:
    """合并接收器 + 补拉同步快照，供 Dashboard / 子进程状态事件使用。"""
    recv = dict(recv_snapshot or {})
    sync = dict(sync_snapshot or {})
    connected = bool(recv.get("connected"))
    if auth_expired:
        state = "auth_expired"
    elif connected:
        state = "connected"
    elif recv.get("last_close_ts") or recv.get("reconnects"):
        state = "disconnected"
    elif recv:
        state = "connecting"
    else:
        state = "idle"
    return {
        "protocol": recv.get("protocol", "desktop_frontier"),
        "state": state,
        "connected": connected,
        "opened": bool(recv.get("opened")),
        "url": recv.get("url", FRONTIER_URL.split("?", 1)[0]),
        "reconnects": int(recv.get("reconnects") or 0),
        "attempt": int(recv.get("attempt") or 0),
        "frames_total": int(recv.get("frames_total") or 0),
        "frames_decoded": int(recv.get("frames_decoded") or 0),
        "messages": int(recv.get("messages") or 0),
        "acks_sent": int(recv.get("acks_sent") or 0),
        "control_frames": int(recv.get("control_frames") or 0),
        "duplicates": int(recv.get("duplicates") or 0),
        "decode_errors": int(recv.get("decode_errors") or 0),
        "text_frames": int(recv.get("text_frames") or 0),
        "last_frame_ts": recv.get("last_frame_ts"),
        "last_open_ts": recv.get("last_open_ts"),
        "last_close_ts": recv.get("last_close_ts"),
        "last_error": str(recv.get("last_error") or ""),
        "close_code": recv.get("close_code"),
        "close_reason": str(recv.get("close_reason") or ""),
        "cursors": recv.get("cursors") or {},
        "sync": sync,
    }


__all__ = [
    "API_URL",
    "APP_ID",
    "APP_NAME",
    "BUILD_NUMBER",
    "DESKTOP_PC_UA",
    "FRONTIER_URL",
    "SDK_VERSION",
    "FrontierCursors",
    "FrontierReceiver",
    "JsonCursorStore",
    "build_frontier_ws_url",
    "build_im_http_url",
    "compute_access_key",
    "decode_conversation",
    "decode_cursors",
    "decode_message_body",
    "desktop_im_query",
    "encode_cursors",
    "message_raw",
    "push_from_response",
    "receiver_status_view",
]

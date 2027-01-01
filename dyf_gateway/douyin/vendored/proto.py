"""最小 Protobuf wire-format 解码器。

DouYin_Spider 用 google.protobuf 生成 pb2 解析 PushFrame/Response/MessageBody。
本模块用纯 Python 解析所需字段，避免引入 google.protobuf 与整套 pb2 生成文件，
从而让 vendored 子集更小、更易整体替换（协议变更只改这里）。
"""
from __future__ import annotations

from typing import Any


def _read_varint(data: bytes, i: int) -> tuple[int, int]:
    result = 0
    shift = 0
    start = i
    while True:
        b = data[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    return result, i - start


def decode_fields(data: bytes) -> dict[int, list[Any]]:
    """把二进制消息解码为 {field_number: [value,...]}。

    wire_type 0=varint, 1=64bit, 2=length-delimited, 5=32bit。
    未知 wire_type 直接跳过（向前兼容协议漂移）。
    """
    fields: dict[int, list[Any]] = {}
    i = 0
    n = len(data)
    while i < n:
        tag, adv = _read_varint(data, i)
        i += adv
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:  # varint
            v, adv = _read_varint(data, i)
            i += adv
            fields.setdefault(field_num, []).append(v)
        elif wire_type == 1:  # 64-bit
            fields.setdefault(field_num, []).append(data[i : i + 8])
            i += 8
        elif wire_type == 2:  # length-delimited
            ln, adv = _read_varint(data, i)
            i += adv
            fields.setdefault(field_num, []).append(data[i : i + ln])
            i += ln
        elif wire_type == 5:  # 32-bit
            fields.setdefault(field_num, []).append(data[i : i + 4])
            i += 4
        else:
            # 未知类型，安全跳过：无法知道长度，放弃剩余（协议漂移容错）
            break
    return fields


def field(fields: dict[int, list[Any]], num: int, default: Any = None) -> Any:
    vals = fields.get(num)
    if not vals:
        return default
    return vals[0]


def field_str(fields: dict[int, list[Any]], num: int, default: str = "") -> str:
    v = field(fields, num, default)
    if isinstance(v, bytes):
        try:
            return v.decode("utf-8", errors="replace")
        except Exception:
            return default
    return v if isinstance(v, str) else default


def field_int(fields: dict[int, list[Any]], num: int, default: int = 0) -> int:
    v = field(fields, num, default)
    if isinstance(v, bytes):
        try:
            return int.from_bytes(v, "little")
        except Exception:
            return default
    return int(v) if isinstance(v, (int, float)) else default


def field_bytes(fields: dict[int, list[Any]], num: int, default: bytes = b"") -> bytes:
    v = field(fields, num, default)
    return v if isinstance(v, bytes) else default


def field_sub(fields: dict[int, list[Any]], num: int) -> dict[int, list[Any]]:
    """取 length-delimited 子消息并递归解码。"""
    b = field_bytes(fields, num)
    if not b:
        return {}
    try:
        return decode_fields(b)
    except Exception:
        return {}


def _enc_varint(n: int) -> bytes:
    """varint 编码（wire-format 基础）。"""
    n = int(n) & 0xFFFFFFFFFFFFFFFF
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _enc_tag(field_num: int, wire_type: int) -> bytes:
    return _enc_varint((field_num << 3) | wire_type)


def enc_varint_field(field_num: int, value: int) -> bytes:
    """编码 varint 字段（wire_type=0）。"""
    return _enc_tag(field_num, 0) + _enc_varint(value)


def enc_str_field(field_num: int, s: str) -> bytes:
    """编码 string 字段（wire_type=2, utf-8）。"""
    data = s.encode("utf-8")
    return _enc_tag(field_num, 2) + _enc_varint(len(data)) + data


def enc_bytes_field(field_num: int, data: bytes) -> bytes:
    """编码 bytes 字段（wire_type=2）。"""
    return _enc_tag(field_num, 2) + _enc_varint(len(data)) + data


def enc_msg_field(field_num: int, payload: bytes) -> bytes:
    """编码嵌套消息字段（wire_type=2）。"""
    return enc_bytes_field(field_num, payload)


# ---- LZ4 block 解压（Frontier Frame payload_encoding="__lz4"） ----
# 移植自 zhinjs/douyin-im（MIT，Copyright (c) 2025-2026 Zhin.js contributors）的
# src/services/im/lz4.ts（原始算法来自 BytedIM SDK module 45331）。


def _decode_lz4_block(src: bytes, dst: bytearray) -> int:
    i = 0
    end = len(src)
    o = 0
    dst_len = len(dst)
    while i < end:
        token = src[i]
        i += 1
        literal_len = token >> 4
        if literal_len > 0:
            extra = literal_len + 240
            while extra == 255 and i < end:
                extra = src[i]
                i += 1
                literal_len += extra
            lit_end = i + literal_len
            if lit_end > end or o + literal_len > dst_len:
                return -i
            dst[o : o + literal_len] = src[i:lit_end]
            i = lit_end
            o += literal_len
            if i == end:
                return o
        if i + 2 > end:
            return -i
        offset = src[i] | (src[i + 1] << 8)
        i += 2
        if offset == 0 or offset > o:
            return -(i - 2)
        match_len = token & 0x0F
        extra = match_len + 240
        while extra == 255 and i < end:
            extra = src[i]
            i += 1
            match_len += extra
        total = match_len + 4
        if o + total > dst_len:
            return -i
        pos = o - offset
        for _ in range(total):
            dst[o] = dst[pos]
            o += 1
            pos += 1
    return o


def lz4_decompress_block(compressed: bytes) -> bytes:
    """解压 Frontier `__lz4` payload；初始缓冲 10x，失败重试 1MB。"""
    out = bytearray(max(len(compressed) * 10, 1))
    written = _decode_lz4_block(compressed, out)
    if written < 0 or written > len(out):
        out = bytearray(1024 * 1024)
        written = _decode_lz4_block(compressed, out)
    if written < 0:
        raise ValueError("lz4 decompress failed")
    return bytes(out[:written])


# ---- Frontier Frame 编解码（移植自 zhinjs/douyin-im frame.ts，MIT） ----


def _uint64_str(value: int) -> str:
    return str(int(value) & 0xFFFFFFFFFFFFFFFF)


class Frame:
    """Frontier `im_proto.Frame` 的轻量表示（seqid/logid 保留 uint64 精确值）。"""

    __slots__ = (
        "frame_type",
        "headers",
        "log_id_new",
        "logid",
        "method",
        "msg_id",
        "payload",
        "payload_encoding",
        "payload_type",
        "seqid",
        "server_timing",
        "service",
    )

    def __init__(
        self,
        *,
        seqid: int = 0,
        logid: int = 0,
        service: int = 0,
        method: int = 0,
        headers: list[tuple[str, str]] | None = None,
        payload_encoding: str = "",
        payload_type: str = "",
        payload: bytes = b"",
        log_id_new: str = "",
        server_timing: str = "",
        msg_id: str = "",
        frame_type: int = 0,
    ):
        self.seqid = int(seqid)
        self.logid = int(logid)
        self.service = int(service)
        self.method = int(method)
        self.headers = list(headers or [])
        self.payload_encoding = payload_encoding or ""
        self.payload_type = payload_type or ""
        self.payload = payload or b""
        self.log_id_new = log_id_new or ""
        self.server_timing = server_timing or ""
        self.msg_id = msg_id or ""
        self.frame_type = int(frame_type or 0)

    def header(self, key: str) -> str | None:
        for k, v in self.headers:
            if k == key:
                return v
        return None

    @property
    def seqid_str(self) -> str:
        return _uint64_str(self.seqid)

    @property
    def logid_str(self) -> str:
        return _uint64_str(self.logid)


def decode_frame(data: bytes) -> Frame:
    """解析二进制 Frame，并在 payload_encoding == "__lz4" 时解压 payload。"""
    f = decode_fields(data)
    payload = field_bytes(f, 8)
    encoding = field_str(f, 6)
    if encoding == "__lz4" and payload:
        payload = lz4_decompress_block(payload)
    headers: list[tuple[str, str]] = []
    for raw in f.get(5, []) or []:
        if not isinstance(raw, (bytes, bytearray)):
            continue
        hf = decode_fields(bytes(raw))
        headers.append((field_str(hf, 1), field_str(hf, 2)))
    return Frame(
        seqid=field_int(f, 1),
        logid=field_int(f, 2),
        service=field_int(f, 3),
        method=field_int(f, 4),
        headers=headers,
        payload_encoding=encoding,
        payload_type=field_str(f, 7),
        payload=payload,
        log_id_new=field_str(f, 9),
        server_timing=field_str(f, 10),
        msg_id=field_str(f, 11),
        frame_type=field_int(f, 12),
    )


def encode_frame(
    *,
    service: int,
    method: int,
    payload: bytes = b"",
    seqid: int | str | None = None,
    logid: int | str | None = None,
    headers: list[tuple[str, str]] | None = None,
    payload_encoding: str = "",
    payload_type: str = "pb",
    log_id_new: str = "",
    server_timing: str = "",
    msg_id: str = "",
    frame_type: int = 0,
) -> bytes:
    """按 protoc 生成代码的默认值语义编码 Frame（所有字段均写出）。"""
    import time as _time

    now = int(_time.time() * 1000)
    seq = now if seqid is None else int(seqid)
    log = now if logid is None else int(logid)
    out = bytearray()
    out += enc_varint_field(1, seq)
    out += enc_varint_field(2, log)
    out += enc_varint_field(3, service)
    out += enc_varint_field(4, method)
    for k, v in headers or []:
        out += enc_msg_field(5, enc_str_field(1, k) + enc_str_field(2, v))
    out += enc_str_field(6, payload_encoding or "")
    out += enc_str_field(7, payload_type or "")
    out += enc_bytes_field(8, payload or b"")
    out += enc_str_field(9, log_id_new or "")
    out += enc_str_field(10, server_timing or "")
    out += enc_str_field(11, msg_id or "")
    out += enc_varint_field(12, frame_type or 0)
    return bytes(out)


def encode_frontier_ack(frame: Frame) -> bytes | None:
    """QoS ACK：need_ack=1 且 is_ack!=1 时回帧；否则 None。"""
    if frame.header("need_ack") != "1" or frame.header("is_ack") == "1":
        return None
    return encode_frame(
        seqid=frame.seqid,
        logid=frame.logid,
        service=frame.service,
        method=frame.method,
        headers=[
            ("is_ack", "1"),
            ("ack_id", frame.log_id_new),
            ("ack_code", "0"),
        ],
        payload_type="",
        log_id_new=frame.log_id_new,
    )


# ---- 通用 protobuf 辅助（map / repeated / Response 信封） ----

def field_list(fields: dict[int, list[Any]], num: int) -> list[Any]:
    """取 repeated 字段全部值（未出现返回空列表）。"""
    return list(fields.get(num) or [])


def field_map_str(fields: dict[int, list[Any]], num: int) -> dict[str, str]:
    """解析 protobuf `map<string,string>`（repeated entry{key=1,value=2}）。"""
    out: dict[str, str] = {}
    for raw in fields.get(num, []) or []:
        if not isinstance(raw, (bytes, bytearray)):
            continue
        try:
            entry = decode_fields(bytes(raw))
        except Exception:
            continue
        k = field_str(entry, 1)
        if k:
            out[k] = field_str(entry, 2)
    return out


def field_map_bytes(fields: dict[int, list[Any]], num: int) -> dict[str, bytes]:
    """解析 protobuf `map<string, message>`，value 保留原始编码字节。"""
    out: dict[str, bytes] = {}
    for raw in fields.get(num, []) or []:
        if not isinstance(raw, (bytes, bytearray)):
            continue
        try:
            entry = decode_fields(bytes(raw))
        except Exception:
            continue
        k = field_str(entry, 1)
        if k:
            out[k] = field_bytes(entry, 2)
    return out


def decode_response(data: bytes) -> dict[str, Any]:
    """解析 `im_proto.Response` 信封；body 为 ResponseBody 的原始字段表。"""
    f = decode_fields(data)
    body_raw = field_bytes(f, 6)
    return {
        "cmd": field_int(f, 1),
        "sequence_id": field_int(f, 2),
        "status_code": field_int(f, 3),
        "error_desc": field_str(f, 4),
        "inbox_type": field_int(f, 5),
        "body": decode_fields(body_raw) if body_raw else {},
        "log_id": field_str(f, 7),
        "headers": field_map_str(f, 8),
    }


def encode_request(
    *,
    cmd: int,
    body: bytes = b"",
    sequence_id: int = 1,
    sdk_version: str = "1.2.1",
    token: str = "",
    refer: int = 3,
    inbox_type: int = 1,
    build_number: str = "",
    device_id: str = "",
    device_platform: str = "windows",
    version_code: str = "1.2.1",
    headers: dict[str, str] | None = None,
    auth_type: int = 1,
    biz: str = "douyin_im_pc",
    access: str = "cpp_sdk",
) -> bytes:
    """编码 `im_proto.Request` 信封（字段号与 zhin-im codec.ts 一致）。"""
    out = bytearray()
    out += enc_varint_field(1, cmd)
    out += enc_varint_field(2, sequence_id)
    out += enc_str_field(3, sdk_version)
    out += enc_str_field(4, token)
    out += enc_varint_field(5, refer)
    out += enc_varint_field(6, inbox_type)
    out += enc_str_field(7, build_number)
    if body:
        out += enc_bytes_field(8, body)
    out += enc_str_field(9, device_id)
    out += enc_str_field(11, device_platform)
    out += enc_str_field(14, version_code)
    for k, v in (headers or {}).items():
        out += enc_msg_field(15, enc_str_field(1, k) + enc_str_field(2, v))
    out += enc_varint_field(18, auth_type)
    out += enc_str_field(21, biz)
    out += enc_str_field(22, access)
    return bytes(out)

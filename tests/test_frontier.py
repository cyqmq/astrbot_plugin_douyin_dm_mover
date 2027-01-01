"""Desktop Frontier 协议层 / HTTP 补拉 / 补拉同步 / 转换透传 回归测试。"""
from __future__ import annotations

import hashlib
import json
import types

import pytest

from tests.helpers import MessageType  # 导入即安装 astrbot 桩
from dyf_gateway.douyin.converter import DouyinConverter
from dyf_gateway.douyin.frontier import (
    BUILD_NUMBER,
    DESKTOP_PC_UA,
    FrontierCursors,
    FrontierReceiver,
    JsonCursorStore,
    build_frontier_ws_url,
    compute_access_key,
    decode_conversation,
    decode_cursors,
    decode_message_body,
    desktop_im_query,
    encode_cursors,
    message_raw,
    push_from_response,
    receiver_status_view,
)
from dyf_gateway.douyin.frontier_sync import (
    CheckpointStore,
    FrontierInboxSync,
    compare_decimal,
    message_index,
)
from dyf_gateway.douyin.im_http import ImHttpClient
from dyf_gateway.douyin.vendored.proto import (
    decode_fields,
    decode_frame,
    decode_response,
    enc_bytes_field,
    enc_msg_field,
    enc_str_field,
    enc_varint_field,
    encode_frame,
    encode_frontier_ack,
    encode_request,
    field_int,
    field_str,
    field_sub,
    lz4_decompress_block,
)


# ---------------------------------------------------------------------------
# 编码辅助（构造服务端响应）
# ---------------------------------------------------------------------------
def _enc_map_entry(key: str, value: bytes) -> bytes:
    return enc_str_field(1, key) + enc_bytes_field(2, value)


def _enc_ext(ext: dict[str, str]) -> bytes:
    return b"".join(
        enc_msg_field(9, enc_str_field(1, k) + enc_str_field(2, v))
        for k, v in ext.items()
    )


def _encode_message_body(
    *,
    conversation_id="0:1:2001:3001",
    conversation_type=1,
    server_message_id=1001,
    index_in_conversation=10,
    conversation_short_id=0,
    message_type=7,
    sender=2001,
    content='{"text":"hello"}',
    ext: dict[str, str] | None = None,
    create_time=1700000000,
    sec_sender="MS4w",
    index_v2=0,
    reference_info: bytes = b"",
) -> bytes:
    out = bytearray()
    out += enc_str_field(1, conversation_id)
    out += enc_varint_field(2, conversation_type)
    out += enc_varint_field(3, server_message_id)
    out += enc_varint_field(4, index_in_conversation)
    out += enc_varint_field(5, conversation_short_id)
    out += enc_varint_field(6, message_type)
    out += enc_varint_field(7, sender)
    out += enc_str_field(8, content)
    out += _enc_ext(ext or {})
    out += enc_varint_field(10, create_time)
    out += enc_str_field(14, sec_sender)
    if index_v2:
        out += enc_varint_field(17, index_v2)
    if reference_info:
        out += enc_msg_field(18, reference_info)
    return bytes(out)


def _encode_response(cmd: int, body_fields: bytes, *, status_code=0, error_desc="") -> bytes:
    return (
        enc_varint_field(1, cmd)
        + enc_varint_field(2, 1)
        + enc_varint_field(3, status_code)
        + enc_str_field(4, error_desc)
        + enc_msg_field(6, body_fields)
    )


def _encode_conversation(
    cid="0:1:2001:3001",
    ctype=1,
    short_id=0,
    name="",
    badge=0,
    members: list[bytes] | None = None,
    inbox_type=1,
) -> bytes:
    out = bytearray()
    out += enc_str_field(1, cid)
    out += enc_varint_field(2, short_id)
    out += enc_varint_field(3, ctype)
    if members:
        page = b"".join(enc_msg_field(1, m) for m in members)
        out += enc_msg_field(6, page)
    out += enc_varint_field(9, inbox_type)
    out += enc_varint_field(10, badge)
    if name:
        out += enc_msg_field(50, enc_str_field(5, name))
    return bytes(out)


# ---------------------------------------------------------------------------
# LZ4 / Frame / ACK
# ---------------------------------------------------------------------------
class TestLz4AndFrame:
    def test_lz4_literal_only(self):
        block = bytes([0x50]) + b"hello"
        assert lz4_decompress_block(block) == b"hello"

    def test_lz4_with_match(self):
        # token=0x40: 4 literals "abcd"; offset=4; match length 4（块在此结束）
        block = bytes([0x40]) + b"abcd" + bytes([4, 0])
        assert lz4_decompress_block(block) == b"abcdabcd"

    def test_lz4_invalid_raises(self):
        with pytest.raises(ValueError):
            lz4_decompress_block(bytes([0x10]) + b"x" + bytes([5, 0]) + bytes([0x00]))

    def test_frame_roundtrip_and_uint64(self):
        seq = (1 << 60) + 12345
        log = (1 << 61) + 7
        data = encode_frame(
            service=1,
            method=1,
            seqid=seq,
            logid=log,
            headers=[("need_ack", "1"), ("k", "v")],
            payload=b"abc",
            payload_type="pb",
            log_id_new="999",
            frame_type=0,
        )
        frame = decode_frame(data)
        assert frame.seqid == seq
        assert frame.logid == log
        assert frame.seqid_str == str(seq)
        assert frame.logid_str == str(log)
        assert frame.header("need_ack") == "1"
        assert frame.header("k") == "v"
        assert frame.payload == b"abc"
        assert frame.payload_type == "pb"
        assert frame.log_id_new == "999"

    def test_frame_lz4_payload_decompress(self):
        payload = b"hello hello"
        # literal-only LZ4 block
        block = bytes([len(payload) << 4]) + payload
        data = encode_frame(
            service=1,
            method=1,
            payload=block,
            payload_encoding="__lz4",
            payload_type="pb",
        )
        frame = decode_frame(data)
        assert frame.payload == payload
        assert frame.payload_encoding == "__lz4"

    def test_ack_only_when_need_ack(self):
        f1 = decode_frame(
            encode_frame(
                service=1,
                method=1,
                seqid=42,
                logid=43,
                headers=[("need_ack", "1")],
                payload_type="pb",
                log_id_new="777",
            )
        )
        ack = encode_frontier_ack(f1)
        assert ack is not None
        ack_frame = decode_frame(ack)
        assert ack_frame.seqid == 42
        assert ack_frame.logid == 43
        assert ack_frame.header("is_ack") == "1"
        assert ack_frame.header("ack_id") == "777"
        assert ack_frame.header("ack_code") == "0"
        assert ack_frame.payload_type == ""

        f2 = decode_frame(
            encode_frame(service=1, method=1, headers=[("need_ack", "1"), ("is_ack", "1")])
        )
        assert encode_frontier_ack(f2) is None
        f3 = decode_frame(encode_frame(service=1, method=1, payload_type="pb"))
        assert encode_frontier_ack(f3) is None


# ---------------------------------------------------------------------------
# 身份 / URL / Request 编码
# ---------------------------------------------------------------------------
class TestDesktopIdentity:
    def test_access_key_and_ws_url(self):
        key = compute_access_key(89, "e0f82475ab9dbf5717d18b4a9c0d7fd0", "123456")
        expected = hashlib.md5(
            "89e0f82475ab9dbf5717d18b4a9c0d7fd0123456f8a69f1719916z".encode()
        ).hexdigest()
        assert key == expected
        url = build_frontier_ws_url("123456", platform="windows")
        assert url.startswith("wss://frontier100-normal.zijieapi.com/ws/v2?")
        for part in (
            "aid=339757",
            "app_name=aweme_im_desktop",
            "device_id=123456",
            "fpid=89",
            "access_key=" + expected,
            "device_platform=windows",
            "qos_level=2",
            "iid=0",
        ):
            assert part in url

    def test_desktop_query(self):
        q = desktop_im_query("999", platform="windows")
        assert q["aid"] == "339757"
        assert q["did"] == "999"
        assert q["version_code"] == "1.2.1"
        assert q["device_platform"] == "windows"

    def test_request_envelope_roundtrip(self):
        body = enc_msg_field(203, enc_varint_field(1, 0))
        req = encode_request(
            cmd=203,
            body=body,
            sequence_id=5,
            device_id="123",
            build_number=BUILD_NUMBER,
            headers={"h": "v"},
        )
        fields = decode_fields(req)
        assert field_int(fields, 1) == 203
        assert field_int(fields, 2) == 5
        assert field_str(fields, 3) == "1.2.1"
        assert field_int(fields, 5) == 3  # refer
        assert field_int(fields, 6) == 1  # inbox_type
        assert field_str(fields, 7) == BUILD_NUMBER
        assert field_str(fields, 9) == "123"
        assert field_int(fields, 18) == 1
        assert field_str(fields, 21) == "douyin_im_pc"
        assert field_str(fields, 22) == "cpp_sdk"
        body_f = field_sub(fields, 8)
        init_f = field_sub(body_f, 203)
        assert field_int(init_f, 1) == 0


# ---------------------------------------------------------------------------
# 游标
# ---------------------------------------------------------------------------
class TestFrontierCursors:
    def test_cursor_codec_roundtrip(self):
        cursors = [
            {"service": 1, "name": "msg_0", "value": "12345678901234567890"},
            {"service": 2, "name": "c2", "value": "0"},
        ]
        raw = encode_cursors(cursors)
        assert decode_cursors(raw) == cursors

    @pytest.mark.parametrize(
        "bad",
        [
            [{"service": 1, "name": "", "value": "1"}],
            [{"service": 1, "name": "x", "value": "abc"}],
            [{"service": -1, "name": "x", "value": "1"}],
        ],
    )
    def test_cursor_codec_rejects_invalid(self, bad):
        with pytest.raises(ValueError):
            encode_cursors(bad)

    def test_decode_truncated(self):
        with pytest.raises(ValueError):
            decode_cursors(b"abc")
        raw = encode_cursors([{"service": 1, "name": "abc", "value": "1"}])
        with pytest.raises(ValueError):
            decode_cursors(raw[:-2])

    def test_control_16_then_32_and_duplicate(self, tmp_path):
        store = JsonCursorStore(str(tmp_path / "cursors.json"))
        cur = FrontierCursors("dev1", store)
        # frame_type 16：服务端请求客户端游标 → 回 frame_type 32 + FILE_NOT_EXIST
        f16 = decode_frame(
            encode_frame(
                service=1,
                method=1,
                frame_type=16,
                headers=[("cursor_file_name", "msg")],
            )
        )
        handled, reply = cur.control(f16)
        assert handled and reply is not None
        rf = decode_frame(reply)
        assert rf.frame_type == 32
        assert rf.service == 9000 and rf.method == 5
        assert rf.header("cursor_file_name") == "FILE_NOT_EXIST"
        assert rf.payload == b""

        # frame_type 32：服务端下发游标
        incoming = [{"service": 1, "name": "m", "value": "10"}]
        f32 = decode_frame(
            encode_frame(
                service=1,
                method=1,
                frame_type=32,
                headers=[("cursor_file_name", "msg")],
                payload=encode_cursors(incoming),
            )
        )
        handled, reply = cur.control(f32)
        assert handled and reply is None
        assert cur.snapshot()["count"] == 1

        # QoS2 去重 / commit
        def qos_frame(value: int):
            return decode_frame(
                encode_frame(
                    service=1,
                    method=1,
                    headers=[
                        ("x-msg-qos", "2"),
                        ("x-msg-cursor_name", "m"),
                        ("x-msg-cursor_value", str(value)),
                    ],
                )
            )

        assert cur.is_duplicate(qos_frame(10)) is True
        assert cur.is_duplicate(qos_frame(11)) is False
        cur.commit(qos_frame(11))
        assert cur.is_duplicate(qos_frame(11)) is True
        assert cur.is_duplicate(qos_frame(12)) is False

        # 持久化后重建实例仍去重
        cur2 = FrontierCursors("dev1", JsonCursorStore(str(tmp_path / "cursors.json")))
        cur2.control(f16)
        assert cur2.is_duplicate(qos_frame(11)) is True
        # 重连后 frame_type 16 应返回已有游标（非 FILE_NOT_EXIST）
        handled, reply2 = cur2.control(f16)
        assert handled and reply2 is not None
        rf2 = decode_frame(reply2)
        assert rf2.header("cursor_file_name") == "msg"
        assert decode_cursors(rf2.payload)[0]["value"] == "11"

    def test_invalid_message_cursor_raises(self):
        cur = FrontierCursors("dev")
        bad = decode_frame(
            encode_frame(
                service=1,
                method=1,
                headers=[("x-msg-qos", "2"), ("x-msg-cursor_name", "m"), ("x-msg-cursor_value", "x")],
            )
        )
        with pytest.raises(ValueError):
            cur.is_duplicate(bad)


# ---------------------------------------------------------------------------
# push 解析
# ---------------------------------------------------------------------------
class TestPushFromResponse:
    def test_cmd500_message_notify(self):
        body = _encode_message_body(
            content='{"text":"hi"}',
            ext={"a:share_item_id": "888"},
            index_in_conversation=3,
            index_v2=7,
            sec_sender="SEC1",
        )
        notify = (
            enc_str_field(2, "0:1:2001:3001")
            + enc_varint_field(3, 1)
            + enc_msg_field(5, body)
        )
        resp = decode_response(_encode_response(500, enc_msg_field(500, notify)))
        raw = push_from_response(500, resp)
        assert raw is not None
        assert raw["message_type"] == 7
        assert raw["conversation_id"] == "0:1:2001:3001"
        assert raw["conversation_type"] == 1
        assert raw["sender"] == 2001
        assert raw["sender_sec_uid"] == "SEC1"
        assert raw["content"] == {"text": "hi"}
        assert raw["share_item_id"] == "888"
        assert raw["server_message_id"] == "1001"
        assert raw["index_in_conversation"] == "3"
        assert raw["index_in_conversation_v2"] == "7"
        assert raw["create_time"] == "1700000000"
        assert raw["ext"] == {"a:share_item_id": "888"}

    def test_cmd504_flat_p2p(self):
        notify = (
            enc_varint_field(1, 1)
            + enc_varint_field(2, 5002)
            + enc_str_field(3, "SEC2")
            + enc_str_field(4, "8888")
            + enc_varint_field(5, 99)
            + enc_varint_field(6, 2)
            + enc_varint_field(7, 7)
            + enc_str_field(8, '{"text":"群消息"}')
            + _enc_ext({"k": "v"})
            + enc_varint_field(10, 1700000001)
        )
        resp = decode_response(_encode_response(504, enc_msg_field(504, notify)))
        raw = push_from_response(504, resp)
        assert raw is not None
        assert raw["conversation_type"] == 2
        assert raw["group_id"] == "8888"
        assert raw["conversation_short_id"] == "99"
        assert raw["sender"] == 5002
        assert raw["content"] == {"text": "群消息"}
        assert raw["message_type"] == 7

    def test_cmd503_stranger(self):
        body = _encode_message_body(conversation_id="0:1:2001:3001", sender=2001)
        notify = enc_msg_field(2, body)
        resp = decode_response(_encode_response(503, enc_msg_field(503, notify)))
        raw = push_from_response(503, resp)
        assert raw is not None
        assert raw["sender"] == 2001

    def test_observable_push_without_message(self):
        resp = decode_response(_encode_response(500, enc_varint_field(999, 1)))
        raw = push_from_response(500, resp)
        assert raw is not None
        assert raw["observable_only"] is True
        assert raw["conversation_id"] == ""

    def test_unrelated_cmd_returns_none(self):
        resp = decode_response(_encode_response(999, b""))
        assert push_from_response(999, resp) is None


# ---------------------------------------------------------------------------
# HTTP protobuf
# ---------------------------------------------------------------------------
class _FakeResponse:
    def __init__(self, content: bytes, status_code: int = 200):
        self.content = content
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self.text = ""


class _FakeHttp:
    def __init__(self, responder):
        self.calls = []
        self._responder = responder

    def request_raw(self, url, method="POST", headers=None, body=None, timeout=None, allow_redirects=True):
        self.calls.append(
            {"url": url, "method": method, "headers": headers, "body": body, "timeout": timeout}
        )
        return self._responder(url, headers, body)


class TestImHttpClient:
    def test_list_threads_request_and_parse(self):
        msg = _encode_message_body(
            conversation_id="0:1:2001:3001",
            sender=2001,
            content='{"text":"hi"}',
            create_time=1700000100,
            index_v2=55,
        )
        conv = _encode_conversation(cid="0:1:2001:3001", ctype=1, name="")
        group = _encode_conversation(cid="8888", ctype=2, short_id=8888, name="测试群", badge=3)
        body = (
            enc_msg_field(1, msg)
            + enc_msg_field(2, conv)
            + enc_msg_field(2, group)
            + enc_varint_field(4, 12)
            + enc_varint_field(5, 1)
        )
        raw = _encode_response(203, enc_msg_field(203, body))

        def responder(url, headers, req_body):
            return _FakeResponse(raw)

        http = _FakeHttp(responder)
        client = ImHttpClient(http, "123456", timeout=20)
        res = client.list_threads(count=50)
        assert res["status_code"] == 0
        assert res["has_more"] is True
        assert res["cursor"] == "12"
        ids = {t["conversation_id"]: t for t in res["threads"]}
        assert set(ids) == {"0:1:2001:3001", "8888"}
        assert ids["0:1:2001:3001"]["last_message"]["index_in_conversation_v2"] == "55"
        assert ids["8888"]["conversation_type"] == 2
        assert ids["8888"]["name"] == "测试群"
        assert ids["8888"]["badge_count"] == 3

        call = http.calls[0]
        assert call["url"].startswith("https://imapi3-normal.zijieapi.com/v2/message/get_by_user_init?")
        assert "device_id=123456" in call["url"]
        assert call["headers"]["x-ss-stub"] == hashlib.md5(call["body"]).hexdigest()
        assert call["headers"]["Content-Type"] == "application/x-protobuf"
        assert call["headers"]["User-Agent"] == DESKTOP_PC_UA
        assert call["timeout"] == 20.0
        req_fields = decode_fields(call["body"])
        assert field_int(req_fields, 1) == 203
        assert field_str(req_fields, 9) == "123456"

    def test_get_messages_request_and_parse(self):
        m1 = _encode_message_body(server_message_id=1, index_in_conversation=20, index_v2=20)
        m2 = _encode_message_body(server_message_id=2, index_in_conversation=21, index_v2=21)
        body = enc_msg_field(1, m1) + enc_msg_field(1, m2) + enc_varint_field(2, 5) + enc_varint_field(3, 0)
        raw = _encode_response(301, enc_msg_field(301, body))

        def responder(url, headers, req_body):
            return _FakeResponse(raw)

        http = _FakeHttp(responder)
        client = ImHttpClient(http, "123456")
        res = client.get_messages(
            "8888",
            conversation_type=2,
            conversation_short_id="8888",
            cursor="21",
            count=50,
        )
        assert res["status_code"] == 0
        assert res["cursor"] == "5"
        # 过滤 anchor index 21
        assert [m["server_message_id"] for m in res["messages"]] == ["1"]

        req_fields = decode_fields(http.calls[0]["body"])
        body_f = field_sub(req_fields, 8)
        cm = field_sub(body_f, 301)
        assert field_str(cm, 1) == "8888"
        assert field_int(cm, 2) == 2
        assert field_int(cm, 3) == 8888
        assert field_int(cm, 4) == 1  # older
        assert field_int(cm, 5) == 21
        assert field_int(cm, 6) == 50
        assert http.calls[0]["url"].startswith("https://imapi3-normal.zijieapi.com/v1/message/get_by_conversation?")

    def test_nonzero_status_returns_error(self):
        raw = _encode_response(203, b"", status_code=1001, error_desc="bad session")
        http = _FakeHttp(lambda url, h, b: _FakeResponse(raw))
        client = ImHttpClient(http, "123")
        res = client.list_threads()
        assert res["status_code"] == 1001
        assert res["status_msg"] == "bad session"
        assert res["threads"] == []

    def test_http_error_raises(self):
        from dyf_gateway.douyin.im_http import ImHttpError

        http = _FakeHttp(lambda url, h, b: _FakeResponse(b"", status_code=500))
        client = ImHttpClient(http, "123")
        with pytest.raises(ImHttpError):
            client.list_threads()

    def test_list_conversations(self):
        conv = _encode_conversation(cid="8888", ctype=2, short_id=8888, name="群A")
        body = enc_msg_field(1, conv) + enc_varint_field(2, 0) + enc_varint_field(3, 7)
        raw = _encode_response(2006, enc_msg_field(2006, body))
        http = _FakeHttp(lambda url, h, b: _FakeResponse(raw))
        client = ImHttpClient(http, "123")
        res = client.list_conversations()
        assert res["status_code"] == 0
        assert res["cursor"] == "7"
        assert res["conversations"][0]["name"] == "群A"
        assert field_int(field_sub(field_sub(decode_fields(http.calls[0]["body"]), 8), 2006), 1) == 1


# ---------------------------------------------------------------------------
# 补拉同步
# ---------------------------------------------------------------------------
class _FakeImClient:
    def __init__(self, threads, history):
        self.threads = threads
        self.history = history
        self.calls = []

    def list_threads(self, count=50, cursor="0", inbox_type=1):
        self.calls.append(("list", count))
        return {"status_code": 0, "status_msg": "", "threads": self.threads, "conversations": [], "messages": []}

    def get_messages(self, thread_id, **kwargs):
        self.calls.append(("get", thread_id, kwargs))
        return {"status_code": 0, "status_msg": "", "messages": self.history.get(thread_id, [])}


def _msg(conv_id, index, sender=2001, mtype=7, text="x"):
    return {
        "conversation_id": conv_id,
        "conversation_type": 2 if conv_id.isdigit() else 1,
        "server_message_id": str(index),
        "index_in_conversation": str(index),
        "index_in_conversation_v2": str(index),
        "conversation_short_id": conv_id if conv_id.isdigit() else "",
        "message_type": mtype,
        "sender": str(sender),
        "content": json.dumps({"text": text}),
        "ext": {},
        "create_time": "1700000000",
        "sec_sender": "",
        "property_list": {},
        "reference_info": None,
    }


class TestFrontierInboxSync:
    def test_compare_decimal(self):
        assert compare_decimal("9", "10") == -1
        assert compare_decimal("010", "10") == 0
        assert compare_decimal("100", "99") == 1
        assert compare_decimal("999999999999999999999", "1000000000000000000000") == -1

    def test_message_index_prefers_v2(self):
        assert message_index({"index_in_conversation_v2": "9", "index_in_conversation": "3"}) == "9"
        assert message_index({"index_in_conversation": "3"}) == "3"
        assert message_index({}) == ""

    def test_seed_and_advance(self, tmp_path):
        sync = FrontierInboxSync(str(tmp_path))
        assert sync.needs_seed() is True
        threads = [
            {
                "conversation_id": "0:1:2001:3001",
                "conversation_type": 1,
                "last_message": _msg("0:1:2001:3001", 50),
            },
            {"conversation_id": "8888", "conversation_type": 2, "last_message": _msg("8888", 7)},
            {"conversation_id": "9999", "conversation_type": 2, "last_message": None},
        ]
        res = sync.seed(_FakeImClient(threads, {}))
        assert res["checkpoints"] == 2
        assert sync.checkpoints["0:1:2001:3001"] == "50"
        assert sync.checkpoints["8888"] == "7"
        assert sync.needs_seed() is False
        # 幂等：非空时跳过
        assert sync.seed(_FakeImClient(threads, {}))["skipped"] is True
        # 单调推进
        assert sync.advance("8888", "6") is False
        assert sync.advance("8888", "8") is True
        assert sync.checkpoints["8888"] == "8"
        # 持久化
        saved = CheckpointStore(str(tmp_path / "frontier_checkpoints.json")).load()
        assert saved["8888"] == "8"

    def test_recover_only_newer_threads_and_history_batch(self, tmp_path):
        sync = FrontierInboxSync(str(tmp_path))
        sync.seed(
            _FakeImClient(
                [
                    {"conversation_id": "0:1:2001:3001", "conversation_type": 1, "last_message": _msg("0:1:2001:3001", 50)},
                    {"conversation_id": "8888", "conversation_type": 2, "last_message": _msg("8888", 7)},
                ],
                {},
            )
        )
        threads = [
            {"conversation_id": "0:1:2001:3001", "conversation_type": 1, "last_message": _msg("0:1:2001:3001", 50)},
            {"conversation_id": "8888", "conversation_type": 2, "last_message": _msg("8888", 9)},
            {"conversation_id": "7777", "conversation_type": 2, "last_message": _msg("7777", 2)},
        ]
        history = {
            "8888": [_msg("8888", 8, sender=5001, text="a"), _msg("8888", 9, sender=5002, text="b")],
            "7777": [_msg("7777", 1, sender=5003, text="c")],
        }
        client = _FakeImClient(threads, history)
        batches = []
        res = sync.recover(client, on_history_batch=lambda raws, t: batches.append((t["conversation_id"], raws)))
        assert res["threads"] == 2
        assert res["messages"] == 3
        assert res["batches"] == 2
        assert [b[0] for b in batches] == ["8888", "7777"]
        assert batches[0][1][0]["content"] == {"text": "a"}
        assert batches[0][1][0]["conversation_type"] == 2
        # 未变会话不拉取
        get_ids = [c[1] for c in client.calls if c[0] == "get"]
        assert get_ids == ["8888", "7777"]
        assert sync.checkpoints["8888"] == "9"
        assert sync.checkpoints["7777"] == "2"
        # 第二次 recover 无新消息 → 不拉取
        client2 = _FakeImClient(threads, history)
        res2 = sync.recover(client2)
        assert res2["messages"] == 0
        assert [c for c in client2.calls if c[0] == "get"] == []

    def test_recover_disabled_advances_only(self, tmp_path):
        sync = FrontierInboxSync(str(tmp_path), recover_enabled=False)
        threads = [
            {"conversation_id": "8888", "conversation_type": 2, "last_message": _msg("8888", 9)},
        ]
        client = _FakeImClient(threads, {"8888": [_msg("8888", 8)]})
        batches = []
        res = sync.recover(client, on_history_batch=lambda r, t: batches.append(r))
        assert res["messages"] == 0
        assert batches == []
        assert sync.checkpoints["8888"] == "9"


# ---------------------------------------------------------------------------
# 接收器帧处理（fake ws）
# ---------------------------------------------------------------------------
class _FakeWs:
    def __init__(self):
        self.sent = []

    def send(self, data, opcode=None):
        self.sent.append((data, opcode))


class TestFrontierReceiver:
    def test_handle_frame_ack_message_cursor_and_duplicate(self, tmp_path):
        raws = []
        statuses = []
        recv = FrontierReceiver(
            sessionid="sid",
            device_id="123456",
            cookie_str="sessionid=sid",
            on_raw_message=raws.append,
            on_status=lambda k, d: statuses.append((k, d)),
            data_dir=str(tmp_path),
        )
        assert "frontier100-normal.zijieapi.com/ws/v2" in recv.url
        assert "pbbp2" not in recv.url
        fake = _FakeWs()
        recv.ws = fake

        # 先下发游标文件（frame_type 16），让 receiver 记住 fileName
        f16 = encode_frame(
            service=1,
            method=1,
            frame_type=16,
            headers=[("cursor_file_name", "msg")],
        )
        recv._handle_frame(f16)
        assert len(fake.sent) == 1
        reply = decode_frame(fake.sent[0][0])
        assert reply.frame_type == 32

        body = _encode_message_body(content='{"text":"hi"}')
        notify = enc_str_field(2, "0:1:2001:3001") + enc_varint_field(3, 1) + enc_msg_field(5, body)
        resp = _encode_response(500, enc_msg_field(500, notify))
        frame_bytes = encode_frame(
            service=1,
            method=1,
            payload=resp,
            payload_type="pb",
            seqid=100,
            logid=101,
            log_id_new="555",
            headers=[
                ("need_ack", "1"),
                ("x-msg-qos", "2"),
                ("x-msg-cursor_name", "m"),
                ("x-msg-cursor_value", "5"),
            ],
        )
        recv._handle_frame(frame_bytes)
        assert len(raws) == 1
        assert raws[0]["content"] == {"text": "hi"}
        assert raws[0]["conversation_type"] == 1
        # ACK 帧 + 业务帧（fake.sent[1]）
        assert len(fake.sent) == 2
        ack = decode_frame(fake.sent[1][0])
        assert ack.header("is_ack") == "1"
        assert ack.header("ack_id") == "555"
        # 游标已 commit
        snap = recv.snapshot()
        assert snap["messages"] == 1
        assert snap["acks_sent"] == 1
        assert snap["control_frames"] == 1
        assert snap["cursors"]["count"] == 1

        # 重复游标值（<= 已提交 5）→ 丢弃，不触发 raw
        dup = encode_frame(
            service=1,
            method=1,
            payload=resp,
            payload_type="pb",
            headers=[
                ("x-msg-qos", "2"),
                ("x-msg-cursor_name", "m"),
                ("x-msg-cursor_value", "5"),
            ],
        )
        recv._handle_frame(dup)
        assert len(raws) == 1
        assert recv.snapshot()["duplicates"] == 1

        # 心跳文本帧不产生错误
        recv._handle_frame("hi")
        recv._handle_frame("ok")
        assert recv.snapshot()["text_frames"] == 0

    def test_status_view_states(self):
        v = receiver_status_view({"connected": True, "messages": 3, "cursors": {"count": 1}}, {"seeded": True})
        assert v["state"] == "connected"
        assert v["connected"] is True
        assert v["protocol"] == "desktop_frontier"
        assert v["sync"]["seeded"] is True
        v2 = receiver_status_view({"connected": False, "last_close_ts": 1.0}, {}, auth_expired=True)
        assert v2["state"] == "auth_expired"
        assert receiver_status_view(None)["state"] == "idle"


# ---------------------------------------------------------------------------
# 转换层透传
# ---------------------------------------------------------------------------
class TestConverterPassThrough:
    def _conv(self, uid=3001):
        return DouyinConverter(lambda: uid)

    def test_declared_group_type_overrides_numeric_fallback(self):
        raw = {
            "message_type": 7,
            "content": {"text": "hi"},
            "conversation_id": "0:1:2001:3001",
            "conversation_type": 2,
            "sender": 2001,
            "server_message_id": "1",
        }
        msg = self._conv().convert(raw)
        assert msg is not None
        assert msg.conversation_type == 2
        assert msg.group_id == "0:1:2001:3001"

    def test_declared_single_type_for_numeric_id(self):
        raw = {
            "message_type": 7,
            "content": {"text": "hi"},
            "conversation_id": "8888",
            "conversation_type": 1,
            "sender": 2001,
            "server_message_id": "1",
        }
        msg = self._conv().convert(raw)
        assert msg is not None
        assert msg.conversation_type == 1
        assert msg.group_id is None
        assert msg.peer_id == "2001"

    def test_content_json_string_and_bytes(self):
        raw = {
            "message_type": 7,
            "content": '{"text":"字符串内容"}',
            "conversation_id": "0:1:2001:3001",
            "sender": 2001,
        }
        msg = self._conv().convert(raw)
        assert msg is not None and msg.text == "字符串内容"
        raw2 = dict(raw, content=b'{"text":"bytes"}')
        msg2 = self._conv().convert(raw2)
        assert msg2 is not None and msg2.text == "bytes"

    def test_share_item_id_from_ext(self):
        raw = {
            "message_type": 110,
            "content": {"text": "图集"},
            "conversation_id": "0:1:2001:3001",
            "conversation_type": 1,
            "sender": 2001,
            "ext": {"a:share_item_id": "555"},
        }
        msg = self._conv().convert(raw)
        assert msg is not None
        assert msg.type is MessageType.IMAGE
        assert msg.card["share_item_id"] == "555"

    def test_raw_preserved_and_metadata_passthrough(self):
        raw = {
            "message_type": 7,
            "content": {"text": "hi"},
            "conversation_id": "0:1:2001:3001",
            "conversation_type": 1,
            "sender": 2001,
            "server_message_id": "9",
            "index_in_conversation_v2": "12",
            "conversation_short_id": "77",
            "ext": {"s:client_message_id": "c1"},
            "property_list": {"se:1": [{"uid": "2001"}]},
        }
        msg = self._conv().convert(raw)
        assert msg is not None
        assert msg.raw is raw
        assert raw["index_in_conversation_v2"] == "12"
        assert raw["ext"]["s:client_message_id"] == "c1"

    def test_message_raw_helper_produces_convertible_raw(self):
        raw = message_raw(
            _msg("8888", 3, sender=5002, text="群文本"),
            cmd=301,
        )
        assert raw["conversation_type"] == 2
        assert raw["group_id"] == "8888"
        msg = self._conv().convert(raw)
        assert msg is not None
        assert msg.type is MessageType.TEXT
        assert msg.text == "群文本"
        assert msg.peer_id == "5002"
        assert msg.conversation_type == 2

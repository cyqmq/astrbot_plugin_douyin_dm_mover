"""第 3 步「抖音接入」回归测试：转换、会话、登录流程、接收状态机、补拉报告、来源适配器。

全部用假传输 / 假接收器 / 假同步，不依赖真实网络与真实账号。
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
import types

import pytest

from douyin_mover.core.model import IncomingMessage, Media, QrCodeInfo, RecoveryReport, Source, SourceStatus
from douyin_mover.douyin import auth as auth_mod
from douyin_mover.douyin import enrich as enrich_mod
from douyin_mover.douyin.auth import CodeWaiter, LoginFlow, LoginResult, friendly_login_error, qr_state_of
from douyin_mover.douyin.converter import MessageConverter, message_id_of
from douyin_mover.douyin.detector import AuthFailureDetector
from douyin_mover.douyin.enrich import VideoEnricher, apply_aweme_detail, item_id_of
from douyin_mover.douyin.names import NameResolver
from douyin_mover.douyin.peer import is_outgoing, resolve_conv, resolve_peer
from douyin_mover.douyin.receiver import Receiver
from douyin_mover.douyin.session import (
    SessionStore,
    cookie_value,
    derive_device_id,
    resolve_device_id,
)
from douyin_mover.douyin.source import DouyinSourceImpl

SELF_UID = 3001
PEER_UID = 2001
PRIVATE_CONV = "0:1:2001:3001"
GROUP_ID = "9001"


# ============================================================
# 工具
# ============================================================


def wait_until(pred, timeout=3.0, interval=0.01):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(interval)
    return pred()


def raw_text(**overrides):
    data = {
        "message_type": 7,
        "content": {"text": "你好", "name": "阿明"},
        "conversation_id": PRIVATE_CONV,
        "conversation_type": 1,
        "sender": PEER_UID,
        "server_message_id": "1001",
        "create_time": "1767250320",
    }
    data.update(overrides)
    return data


def make_converter(self_uid=SELF_UID, names=None, chats=None):
    names = names if names is not None else {str(PEER_UID): "阿明", "4001": "小红"}
    chats = chats if chats is not None else {GROUP_ID: "福利群"}
    return MessageConverter(
        lambda: self_uid,
        lambda uid, sec="": names.get(str(uid), ""),
        lambda cid, kind="group": chats.get(str(cid), ""),
    )


class Recorder:
    def __init__(self):
        self.messages: list[IncomingMessage] = []
        self.statuses: list[SourceStatus] = []
        self.reports: list[RecoveryReport] = []

    def on_message(self, msg):
        self.messages.append(msg)

    def on_status(self, status):
        self.statuses.append(status)

    def on_recovered(self, report):
        self.reports.append(report)


# ============================================================
# 1. 对端解析与失效检测
# ============================================================


class TestPeerAndDetector:
    def test_resolve_peer_either_order(self):
        assert resolve_peer("0:1:2001:3001", 3001) == "2001"
        assert resolve_peer("0:1:3001:2001", 3001) == "2001"
        assert resolve_peer("0:1:3001:3001", 3001) is None
        assert resolve_peer("0:1:2001:3001", None) is None
        assert resolve_peer("9001", 3001) is None

    def test_resolve_conv_group_and_private(self):
        assert resolve_conv("9001", None) == (2, "9001")
        assert resolve_conv("9001", 1) == (1, None)
        assert resolve_conv(PRIVATE_CONV, 2) == (2, PRIVATE_CONV)
        assert resolve_conv(PRIVATE_CONV, None) == (1, None)

    def test_is_outgoing(self):
        assert is_outgoing(3001, 3001) is True
        assert is_outgoing("3001", 3001) is True
        assert is_outgoing(2001, 3001) is False
        assert is_outgoing(None, 3001) is False

    def test_detector_close_code_keyword_and_silence(self):
        det = AuthFailureDetector(watchdog_minutes=1)
        assert det.check_close(4011, "") is True
        assert det.check_close(1006, "") is False
        assert det.check_close(1006, "status_code=4012, msg=x") is True
        assert det.check_error("session expired") is True
        assert det.check_text("normal close") is False
        assert det.check_silence(None) is True
        assert det.check_silence(time.time()) is False
        assert det.check_silence(time.time() - 120) is True
        assert AuthFailureDetector(watchdog_minutes=0).check_silence(None) is False


# ============================================================
# 2. 消息转换
# ============================================================


class TestConverter:
    def test_private_text_uses_nickname_and_combined_id(self):
        msg = make_converter().convert(raw_text())
        assert msg is not None
        assert msg.kind == "text"
        assert msg.text == "你好"
        assert msg.source.kind == "private"
        assert msg.source.chat_id == "2001"
        assert msg.source.chat_name == "阿明"
        assert msg.source.sender_id == "2001"
        assert msg.source.sender_name == "阿明"
        assert msg.id == f"{PRIVATE_CONV}:1001"
        assert msg.ts == 1767250320.0
        assert msg.recovered is False

    def test_self_message_and_skip_types_filtered(self):
        conv = make_converter()
        assert conv.convert(raw_text(sender=SELF_UID)) is None
        assert conv.convert(raw_text(message_type=50001)) is None
        assert conv.convert(raw_text(message_type=50002)) is None
        assert conv.convert(raw_text(stranger=True)) is None
        assert conv.convert(raw_text(observable_only=True)) is None
        assert conv.convert(raw_text(conversation_id="")) is None
        assert conv.convert({}) is None

    def test_no_uid_as_display_name(self):
        conv = make_converter(names={})
        msg = conv.convert(raw_text(content={"text": "hi"}))
        assert msg is not None
        assert msg.source.chat_name == ""
        assert msg.source.sender_name == ""
        assert "2001" not in msg.source.chat_name

    def test_group_text_has_group_and_member(self):
        raw = raw_text(
            conversation_id=GROUP_ID,
            conversation_type=2,
            sender=4001,
            content={"text": "群里好", "name": "小红"},
        )
        msg = make_converter().convert(raw)
        assert msg is not None
        assert msg.source.kind == "group"
        assert msg.source.chat_id == GROUP_ID
        assert msg.source.chat_name == "福利群"
        assert msg.source.sender_id == "4001"
        assert msg.source.sender_name == "小红"

    def test_group_nickname_falls_back_to_provider(self):
        raw = raw_text(
            conversation_id=GROUP_ID,
            conversation_type=2,
            sender=4001,
            sender_sec_uid="MS4wSEC",
            content={"text": "群里好"},
        )
        seen = {}

        def nickname(uid, sec=""):
            seen["args"] = (uid, sec)
            return "小红"

        conv = MessageConverter(lambda: SELF_UID, nickname, lambda cid, kind="group": "福利群")
        msg = conv.convert(raw)
        assert msg is not None
        assert msg.source.sender_name == "小红"
        assert seen["args"] == ("4001", "MS4wSEC")

    def test_image_with_multiple_urls_and_empty_resource(self):
        raw = raw_text(
            message_type=27,
            content={
                "resource_url": {
                    "origin_url_list": ["https://img/1.jpg", "https://img/2.jpg"],
                }
            },
        )
        msg = make_converter().convert(raw)
        assert msg is not None
        assert msg.kind == "image"
        assert [m.url for m in msg.media] == ["https://img/1.jpg", "https://img/2.jpg"]
        assert all(m.type == "image" for m in msg.media)

        raw_empty = raw_text(message_type=27, content={"resource_url": None})
        msg2 = make_converter().convert(raw_empty)
        assert msg2 is not None and msg2.kind == "image" and msg2.media == []

        raw_str = raw_text(message_type=27, content={"resource_url": {"url_list": "https://img/x.jpg"}})
        msg3 = make_converter().convert(raw_str)
        assert msg3 is not None and [m.url for m in msg3.media] == ["https://img/x.jpg"]

    def test_emoji_and_voice(self):
        emoji = make_converter().convert(
            raw_text(message_type=5, content={"url": "https://e/1.gif"})
        )
        assert emoji is not None and emoji.kind == "emoji"
        assert emoji.media == [Media(type="emoji", url="https://e/1.gif")]

        voice = make_converter().convert(
            raw_text(message_type=17, content={"resource_url": {"url_list": ["https://v/1.mp3"]}})
        )
        assert voice is not None and voice.kind == "voice"
        assert voice.media == [Media(type="voice", url="https://v/1.mp3")]

    def test_video_card_has_title_link_cover(self):
        raw = raw_text(
            message_type=8,
            content={
                "itemId": "7399",
                "content_title": "好看的海",
                "cover_url": {"url_list": ["https://c/cover.jpg"]},
            },
        )
        msg = make_converter().convert(raw)
        assert msg is not None
        assert msg.kind == "video_card"
        assert msg.title == "好看的海"
        assert msg.text == "好看的海"
        assert msg.link == "https://www.douyin.com/video/7399"
        assert msg.media == [Media(type="image", url="https://c/cover.jpg")]

    def test_album_share_and_missing_share_id(self):
        raw = raw_text(
            message_type=77,
            content={"content_title": "图集标题", "desc": "图集简介"},
            share_item_id="5555",
        )
        msg = make_converter().convert(raw)
        assert msg is not None
        assert msg.kind == "image"
        assert msg.title == "图集标题"
        assert msg.text == "图集简介"
        assert msg.link == "https://www.douyin.com/note/5555"

        raw_no_id = raw_text(message_type=110, content={"text": "转发内容"}, share_item_id="")
        msg2 = make_converter().convert(raw_no_id)
        assert msg2 is not None and msg2.kind == "other" and msg2.text == "转发内容"

    def test_unknown_type_degrades_to_other(self):
        msg = make_converter().convert(raw_text(message_type=999, content={"text": "新类型"}))
        assert msg is not None and msg.kind == "other" and msg.text == "新类型"
        msg2 = make_converter().convert(
            raw_text(message_type=999, content={}, content_text="纯文本内容")
        )
        assert msg2 is not None and msg2.text == "纯文本内容"
        # content 是 JSON 字符串时不会把 JSON 原文当正文
        raw_json = raw_text(message_type=999)
        raw_json["content"] = json.dumps({"text": "json正文"})
        msg3 = make_converter().convert(raw_json)
        assert msg3 is not None and msg3.text == "json正文"

    def test_content_as_json_string_and_text_fallback(self):
        raw = raw_text()
        raw["content"] = '{"text": "字符串正文"}'
        msg = make_converter().convert(raw)
        assert msg is not None and msg.text == "字符串正文"
        raw2 = raw_text(content={}, content_text="不是JSON")
        msg2 = make_converter().convert(raw2)
        assert msg2 is not None and msg2.text == "不是JSON"

    def test_recovered_flag_and_millisecond_timestamp(self):
        raw = raw_text(create_time="1767250320000")
        msg = make_converter().convert(raw, recovered=True)
        assert msg is not None and msg.recovered is True
        assert msg.ts == 1767250320.0

    def test_message_id_fallbacks(self):
        assert message_id_of({"server_message_id": "0", "client_message_id": "c9"}, "c") == "c:c9"
        assert message_id_of({"index_in_conversation_v2": "007"}, "c") == "c:i007"
        hashed = message_id_of({"sender": "1", "message_type": "7", "content_text": "x"}, "c")
        assert hashed.startswith("c:h") and len(hashed) == len("c:h") + 12

    def test_nickname_provider_accepts_single_arg(self):
        conv = MessageConverter(lambda: SELF_UID, lambda uid: f"名字{uid}")
        msg = conv.convert(raw_text(content={"text": "x"}))
        assert msg is not None and msg.source.chat_name == "名字2001"


# ============================================================
# 3. 作品详情补全
# ============================================================


class TestEnrich:
    def _video_msg(self):
        return IncomingMessage(
            id="c:1",
            source=Source(kind="private", chat_id="2001", chat_name="阿明"),
            kind="video_card",
            text="原标题",
            title="原标题",
            link="https://www.douyin.com/video/7399",
            media=[Media(type="image", url="https://c/old.jpg")],
        )

    def test_item_id_of(self):
        msg = self._video_msg()
        assert item_id_of(msg) == "7399"
        msg.link = "https://www.douyin.com/note/888?x=1"
        assert item_id_of(msg) == "888"
        msg.link = "https://example.com/abc"
        assert item_id_of(msg) == ""

    def test_apply_video_detail(self):
        msg = self._video_msg()
        detail = {
            "desc": "视频简介",
            "cover": "https://c/new.jpg",
            "play_url": "https://v/play.mp4",
            "images": [],
            "error": "",
        }
        out = apply_aweme_detail(msg, detail)
        assert out.title == "原标题"
        assert "视频简介" in out.text
        assert out.link == "https://www.douyin.com/video/7399"
        urls = [m.url for m in out.media]
        assert "https://c/new.jpg" in urls
        assert "https://v/play.mp4" in urls
        video = [m for m in out.media if m.type == "video"][0]
        assert video.cover == "https://c/new.jpg"

    def test_apply_album_detail_switches_to_note_link(self):
        msg = self._video_msg()
        msg.kind = "image"
        msg.title = ""
        msg.text = ""
        detail = {
            "desc": "图集简介",
            "cover": "https://c/cover.jpg",
            "play_url": "",
            "images": ["https://i/1.jpg", "https://i/2.jpg"],
            "error": "",
        }
        out = apply_aweme_detail(msg, detail)
        assert out.link == "https://www.douyin.com/note/7399"
        assert out.title == "图集简介"
        assert [m.url for m in out.media if m.type == "image"] == [
            "https://c/old.jpg",
            "https://c/cover.jpg",
            "https://i/1.jpg",
            "https://i/2.jpg",
        ]
        assert not any(m.type == "video" for m in out.media)

    def test_apply_detail_error_or_empty_is_noop(self):
        msg = self._video_msg()
        before = (msg.text, msg.title, msg.link, list(msg.media))
        assert apply_aweme_detail(msg, {"error": "x"}) is msg
        assert apply_aweme_detail(msg, None) is msg
        assert (msg.text, msg.title, msg.link, list(msg.media)) == before

    def test_video_enricher_should_enrich_and_call(self, monkeypatch):
        calls = []

        def fake_detail(http, item_id, timeout=8):
            calls.append((http, item_id, timeout))
            return {"desc": "详情", "cover": "", "play_url": "", "images": [], "error": ""}

        monkeypatch.setattr(enrich_mod, "fetch_aweme_detail", fake_detail)
        enricher = VideoEnricher(lambda: "HTTP", timeout=3)
        msg = self._video_msg()
        assert enricher.should_enrich(msg) is True
        enricher.enrich(msg)
        assert calls == [("HTTP", "7399", 3.0)]
        assert "详情" in msg.text

        text_msg = IncomingMessage(id="c:2", source=Source(kind="private", chat_id="1"), kind="text", text="x")
        assert enricher.should_enrich(text_msg) is False
        assert VideoEnricher(lambda: None).enrich(msg) is msg


# ============================================================
# 4. 会话保存与设备号
# ============================================================


class TestSessionStore:
    def test_save_load_valid_clear(self, tmp_path):
        store = SessionStore(str(tmp_path))
        assert store.load() is None and store.has_valid() is False
        saved = store.save(
            {
                "cookie_str": "sessionid=s1; uid_tt=9",
                "uid": "3001",
                "nickname": "搬运小号",
                "avatar": "http://a.png",
                "evil": "drop-me",
            }
        )
        assert "evil" not in saved
        assert saved["saved_at"] > 0
        data = store.load()
        assert data is not None
        assert data["cookie_str"] == "sessionid=s1; uid_tt=9"
        assert data["uid"] == "3001"
        assert data["nickname"] == "搬运小号"
        assert store.has_valid() is True
        assert store.cookie_str() == "sessionid=s1; uid_tt=9"
        assert not (tmp_path / "session.json.tmp").exists()

        store.clear()
        assert store.load() is None and store.has_valid() is False
        assert not (tmp_path / "session.json").exists()

    def test_invalid_cookie_or_corrupt_file(self, tmp_path):
        store = SessionStore(str(tmp_path))
        store.save({"cookie_str": "uid_tt=1", "uid": "3001"})
        assert store.load() is not None
        assert store.has_valid() is False
        (tmp_path / "session.json").write_text("{bad json", encoding="utf-8")
        assert store.load() is None

    def test_cookie_value(self):
        assert cookie_value("a=1; sessionid=abc; b=2", "sessionid") == "abc"
        assert cookie_value("a=1", "sessionid") == ""
        assert cookie_value("", "sessionid") == ""

    def test_resolve_device_id_priority(self, tmp_path):
        assert resolve_device_id(str(tmp_path), "sessionid=x", "1234567890") == "1234567890"
        did = resolve_device_id(str(tmp_path), "sessionid=x")
        assert did.isdigit() and len(did) == 19
        assert did == derive_device_id("x")
        # 第二次读缓存
        assert resolve_device_id(str(tmp_path), "sessionid=other") == did
        cache = json.loads((tmp_path / "device_id.json").read_text(encoding="utf-8"))
        assert cache["device_id"] == did


# ============================================================
# 5. 登录：验证码等待器与扫码流程
# ============================================================


class TestCodeWaiter:
    def test_submit_only_while_waiting(self):
        waiter = CodeWaiter(timeout=1)
        assert waiter.submit("123456") is False
        result = {}

        def worker():
            result["code"] = waiter.wait("138****", "sms")

        t = threading.Thread(target=worker)
        t.start()
        assert wait_until(lambda: waiter.waiting)
        assert waiter.mobile == "138****"
        assert waiter.kind == "sms"
        assert waiter.submit("123456") is True
        t.join(2)
        assert result["code"] == "123456"
        assert waiter.waiting is False
        assert waiter.mobile == ""

    def test_wait_timeout_returns_empty(self):
        waiter = CodeWaiter(timeout=30)
        assert waiter.wait("138", "sms", timeout=0.05) == ""

    def test_cancel_wakes_waiter_with_empty(self):
        waiter = CodeWaiter(timeout=5)
        result = {}

        def worker():
            result["code"] = waiter.wait("", "password")

        t = threading.Thread(target=worker)
        t.start()
        assert wait_until(lambda: waiter.waiting)
        waiter.cancel()
        t.join(2)
        assert result["code"] == ""
        assert waiter.submit("pw") is False

    def test_submit_blank_rejected(self):
        waiter = CodeWaiter(timeout=1)
        assert waiter.submit("  ") is False
        waiter.reset()
        assert waiter.waiting is False


class FakeLoginHttp:
    device_id = "123456"
    guid = "g"

    def has_desktop_device(self):
        return True


class TestLoginFlow:
    def test_qr_state_mapping_and_friendly_errors(self):
        assert qr_state_of("scanned")[0] == "scanned"
        assert qr_state_of("confirmed")[0] == "confirmed"
        assert qr_state_of("expired")[0] == "expired"
        assert qr_state_of("verifying")[0] == "pending"
        assert qr_state_of("其他文字")[0] == "pending"
        assert friendly_login_error("QR code expired") == "二维码已过期，请重新获取"
        assert "超时" in friendly_login_error("QR login timeout; last=new")
        assert "安全验证" in friendly_login_error("需要浏览器安全验证（当前 Python 后端暂不支持）")
        assert "验证码" in friendly_login_error("等待短信验证码超时")
        assert friendly_login_error("") == "登录没有成功，请重试"
        assert friendly_login_error("boom").startswith("登录没有成功：")

    def _patch_qr(self, monkeypatch, poll):
        qr_calls = []

        def fake_get_qrcode(http):
            qr_calls.append(http)
            return {"token": "tk", "qrcodeBase64": "QUJD", "qrcodeIndexUrl": "https://qr/x"}

        monkeypatch.setattr(auth_mod, "get_qrcode", fake_get_qrcode)
        monkeypatch.setattr(auth_mod, "poll_qr_confirm", poll)
        return qr_calls

    def test_sms_flow_success(self, tmp_path, monkeypatch):
        waiter = CodeWaiter(timeout=5)
        captured = {}

        async def fake_poll(http, token, options):
            captured["token"] = token
            captured["timeoutMs"] = options["timeoutMs"]
            await options["onStatus"]("scanned")
            task = asyncio.create_task(options["onMfa"]({"maskedMobile": "138****1234"}))
            for _ in range(200):
                if waiter.waiting:
                    break
                await asyncio.sleep(0.01)
            assert waiter.waiting and waiter.mobile == "138****1234"
            assert waiter.submit("654321") is True
            captured["code"] = await task
            await options["onStatus"]("confirmed")
            return {
                "cookies": "sessionid=xyz; uid_tt=7",
                "platformUid": "3001",
                "profile": {"sec_uid": "MS4w", "nickname": "阿明", "avatar": "http://a"},
                "bd_ticket": {"ts_sign": "t"},
            }

        self._patch_qr(monkeypatch, fake_poll)
        qrs = []
        states = []
        flow = LoginFlow(
            str(tmp_path),
            waiter=waiter,
            on_qr=qrs.append,
            on_state=lambda s, d: states.append((s, d)),
            timeout=120,
            http_factory=FakeLoginHttp,
        )
        result = asyncio.run(flow.login())
        assert result.cookie_str == "sessionid=xyz; uid_tt=7"
        assert result.uid == "3001"
        assert result.sec_uid == "MS4w"
        assert result.device_id == "123456"
        assert result.profile["nickname"] == "阿明"
        assert result.bd_ticket == {"ts_sign": "t"}
        assert qrs[0]["qrcodeBase64"] == "QUJD"
        assert captured["code"] == "654321"
        assert captured["token"] == "tk"
        assert captured["timeoutMs"] == 120000
        assert [s for s, _ in states][:2] == ["pending", "scanned"]
        assert ("confirmed", "已确认登录") in states
        # 设备身份文件已落盘
        assert (tmp_path / "device.json").exists()

    def test_password_flow_and_cancel(self, tmp_path, monkeypatch):
        waiter = CodeWaiter(timeout=5)

        async def fake_poll(http, token, options):
            task = asyncio.create_task(options["onMfa"]({"kind": "password"}))
            for _ in range(200):
                if waiter.waiting:
                    break
                await asyncio.sleep(0.01)
            assert waiter.kind == "password"
            assert waiter.submit("pw123") is True
            password = await task
            assert password == "pw123"
            raise RuntimeError("QR code expired")

        self._patch_qr(monkeypatch, fake_poll)
        flow = LoginFlow(str(tmp_path), waiter=waiter, timeout=120, http_factory=FakeLoginHttp)
        with pytest.raises(RuntimeError, match="expired"):
            asyncio.run(flow.login())

    def test_mfa_timeout_raises(self, tmp_path, monkeypatch):
        waiter = CodeWaiter(timeout=30)

        async def fake_poll(http, token, options):
            # 立刻取消等待，模拟用户未输入/登出
            threading.Timer(0.05, waiter.cancel).start()
            await options["onMfa"]({"maskedMobile": "138"})
            return {}

        self._patch_qr(monkeypatch, fake_poll)
        flow = LoginFlow(str(tmp_path), waiter=waiter, timeout=120, http_factory=FakeLoginHttp)
        with pytest.raises(RuntimeError, match="等待短信验证码超时"):
            asyncio.run(flow.login())


# ============================================================
# 6. 接收编排（假接收器 / 假同步）
# ============================================================


class FakeReceiver:
    """内存版 FrontierReceiver：记录构造参数，手动触发 open/close/error/raw。"""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.on_raw_message = kwargs["on_raw_message"]
        self.on_status = kwargs["on_status"]
        self.on_frame = kwargs["on_frame"]
        self.auto_reconnect = kwargs.get("auto_reconnect", True)
        self.started = False
        self.stopped = False
        self.ws_closed = 0
        self._stop = threading.Event()
        self.ws = types.SimpleNamespace(close=self._ws_close)

    def start_blocking(self):
        self.started = True
        self._stop.wait(5)

    def stop(self):
        self.stopped = True
        self._stop.set()

    def _ws_close(self):
        self.ws_closed += 1
        self.on_status("close", "status_code=1006, msg=closed by client")

    def emit_open(self):
        self.on_status("open", "Frontier WebSocket connection open")

    def emit_close(self, code=1006):
        self.on_status("close", f"status_code={code}, msg=test")

    def emit_error(self, text):
        self.on_status("error", text)

    def emit_raw(self, raw):
        self.on_frame()
        self.on_raw_message(raw)


class FakeSync:
    """内存版 FrontierInboxSync。"""

    def __init__(
        self,
        data_dir=None,
        *,
        checkpoints=None,
        seed_threads=2,
        listed=None,
        recover_batches=None,
        seed_error=None,
        recover_error=None,
        last_ts=0.0,
        **kwargs,
    ):
        self.checkpoints = dict(checkpoints or {})
        self.seed_threads = seed_threads
        self.listed = listed
        self.recover_batches = recover_batches or []
        self.seed_error = seed_error
        self.recover_error = recover_error
        self.last_ts = last_ts
        self.advanced = []
        self.seed_calls = 0
        self.recover_calls = 0
        self.kwargs = kwargs

    def needs_seed(self):
        return len(self.checkpoints) == 0

    def advance_message(self, raw):
        self.advanced.append(raw)
        return True

    def last_sync_ts(self):
        return self.last_ts

    def seed(self, client):
        self.seed_calls += 1
        if self.seed_error:
            raise RuntimeError(self.seed_error)
        for i in range(self.seed_threads):
            self.checkpoints[f"conv{i}"] = "5"
        return {"threads": self.seed_threads, "checkpoints": self.seed_threads}

    def recover(self, client, *, on_history_batch=None):
        self.recover_calls += 1
        if self.recover_error:
            return {"error": self.recover_error, "listed": 0, "threads": 0, "messages": 0}
        for thread, raws in self.recover_batches:
            if on_history_batch is not None:
                on_history_batch(raws, thread)
        listed = len(self.listed) if self.listed is not None else len(self.recover_batches)
        return {
            "threads": len(self.recover_batches),
            "messages": sum(len(r) for _, r in self.recover_batches),
            "batches": len(self.recover_batches),
            "listed": listed,
        }


def make_receiver(tmp_path, sync, *, clock=None, listener=None, **overrides):
    rec = listener or Recorder()
    clock = clock or (lambda: 1000.0)
    created: list[FakeReceiver] = []

    def factory(**kwargs):
        r = FakeReceiver(**kwargs)
        created.append(r)
        return r

    defaults = dict(
        cookie_str="sessionid=abc; uid_tt=1",
        device_id="1234567890",
        data_dir=str(tmp_path),
        converter=make_converter(),
        on_message=rec.on_message,
        on_report=rec.on_recovered,
        on_state=lambda state, detail: rec.statuses.append(
            SourceStatus(state=state, last_error=detail)
        ),
        receiver_factory=factory,
        http_factory=lambda: object(),
        client_factory=lambda http, did: object(),
        sync_factory=lambda data_dir, **kw: sync,
        clock=clock,
        watchdog_interval=3600,
    )
    defaults.update(overrides)
    recv = Receiver(**defaults)
    return recv, created, rec


class TestReceiver:
    def test_open_seeds_and_reports_first_connect(self, tmp_path):
        sync = FakeSync(seed_threads=3)
        recv, created, rec = make_receiver(tmp_path, sync)
        recv.start()
        assert wait_until(lambda: created and created[0].started)
        assert recv.state() == "connecting"
        created[0].emit_open()
        assert wait_until(lambda: len(rec.reports) == 1)
        report = rec.reports[0]
        assert report.reason == "first_connect"
        assert report.ok is True
        assert report.conversations == 3
        assert report.recovered == 0
        assert "3 个会话" in report.summary()
        assert sync.seed_calls == 1
        assert recv.state() == "receiving"
        assert rec.statuses[0].state == "online"
        snap = recv.snapshot()
        assert snap["connected"] is True and snap["connected_at"] == 1000.0
        recv.stop()
        assert recv.state() == "stopped"
        assert created[0].stopped is True
        assert rec.statuses[-1].state == "stopped"

    def test_live_message_forwarded_and_checkpoint_advanced(self, tmp_path):
        sync = FakeSync()
        recv, created, rec = make_receiver(tmp_path, sync)
        recv.start()
        assert wait_until(lambda: created)
        created[0].emit_open()
        assert wait_until(lambda: len(rec.reports) == 1)
        raw = raw_text(server_message_id="2001")
        created[0].emit_raw(raw)
        assert wait_until(lambda: len(rec.messages) == 1)
        msg = rec.messages[0]
        assert msg.kind == "text" and msg.text == "你好"
        assert msg.source.chat_name == "阿明"
        assert msg.id == f"{PRIVATE_CONV}:2001"
        assert sync.advanced == [raw]
        snap = recv.snapshot()
        assert snap["messages"] == 1 and snap["last_message_at"] == 1000.0
        # 自己发的消息不转发但同样推进检查点
        created[0].emit_raw(raw_text(sender=SELF_UID, server_message_id="2002"))
        assert len(rec.messages) == 1
        assert len(sync.advanced) == 2
        recv.stop()

    def test_close_then_reopen_recovers_without_forwarding(self, tmp_path):
        sync = FakeSync(
            checkpoints={PRIVATE_CONV: "5"},
            listed=[{"conversation_id": PRIVATE_CONV}],
            recover_batches=[
                (
                    {"conversation_id": PRIVATE_CONV, "name": "阿明"},
                    [
                        raw_text(server_message_id="1002"),
                        raw_text(server_message_id="1003"),
                        raw_text(server_message_id="1004", sender=SELF_UID),
                    ],
                )
            ],
        )
        recv, created, rec = make_receiver(tmp_path, sync)
        recv.start()
        assert wait_until(lambda: created)
        ws = created[0]
        ws.emit_open()
        assert wait_until(lambda: len(rec.reports) == 1)
        first = rec.reports[0]
        assert first.reason == "disconnect"
        assert first.recovered == 2
        assert first.conversations == 1
        assert first.conversations_detail == [
            {"chat_id": "2001", "chat_name": "阿明", "kind": "private", "count": 2}
        ]
        assert rec.messages == []  # 补拉只记录不转发

        ws.emit_close(1006)
        assert recv.state() == "reconnecting"
        assert rec.statuses[-1].state == "reconnecting"
        ws.emit_open()
        assert wait_until(lambda: len(rec.reports) == 2)
        second = rec.reports[1]
        assert second.reason == "server_close"
        assert second.recovered == 2
        assert sync.recover_calls == 2
        assert rec.messages == []
        recv.stop()

    def test_existing_checkpoints_on_first_open_recover_with_gap(self, tmp_path):
        sync = FakeSync(
            checkpoints={PRIVATE_CONV: "5"},
            listed=[{"conversation_id": "a"}, {"conversation_id": "b"}, {"conversation_id": "c"}],
            recover_batches=[],
            last_ts=880.0,
        )
        recv, created, rec = make_receiver(tmp_path, sync, clock=lambda: 1000.0)
        recv.start()
        assert wait_until(lambda: created)
        created[0].emit_open()
        assert wait_until(lambda: len(rec.reports) == 1)
        report = rec.reports[0]
        assert report.reason == "disconnect"
        assert report.gap_seconds == 120.0
        assert report.conversations == 3
        assert report.recovered == 0
        assert "没有漏消息" in report.summary()
        assert sync.seed_calls == 0 and sync.recover_calls == 1
        recv.stop()

    def test_auth_failure_close_code_marks_needs_login(self, tmp_path):
        sync = FakeSync()
        recv, created, rec = make_receiver(tmp_path, sync)
        recv.start()
        assert wait_until(lambda: created)
        ws = created[0]
        ws.emit_open()
        assert wait_until(lambda: len(rec.reports) == 1)
        ws.emit_close(4011)
        assert wait_until(lambda: recv.state() == "needs_login")
        assert ws.auto_reconnect is False
        assert ws.stopped is True
        assert rec.statuses[-1].state == "needs_login"
        assert "重新扫码" in rec.statuses[-1].last_error
        # 失效后不再响应连接事件
        ws.emit_open()
        assert recv.state() == "needs_login"
        recv.stop()

    def test_error_keyword_marks_needs_login(self, tmp_path):
        sync = FakeSync()
        recv, created, rec = make_receiver(tmp_path, sync)
        recv.start()
        assert wait_until(lambda: created)
        created[0].emit_open()
        assert wait_until(lambda: len(rec.reports) == 1)
        created[0].emit_error("session expired")
        assert wait_until(lambda: recv.state() == "needs_login")
        recv.stop()

    def test_watchdog_heartbeat_timeout_forces_reconnect(self, tmp_path):
        now = [1000.0]
        sync = FakeSync(checkpoints={PRIVATE_CONV: "5"}, listed=[{"conversation_id": PRIVATE_CONV}])
        recv, created, rec = make_receiver(
            tmp_path,
            sync,
            clock=lambda: now[0],
            watchdog_seconds=60.0,
        )
        recv.start()
        assert wait_until(lambda: created)
        ws = created[0]
        ws.emit_open()
        assert wait_until(lambda: len(rec.reports) == 1)

        now[0] = 1050.0
        recv._watchdog_tick()  # 50 秒无数据：未超时
        assert ws.ws_closed == 0 and recv.state() == "receiving"

        now[0] = 1100.0
        recv._watchdog_tick()  # 100 秒无数据：判定僵死，关闭连接
        assert ws.ws_closed == 1
        assert recv.state() == "reconnecting"
        ws.emit_open()
        assert wait_until(lambda: len(rec.reports) == 2)
        assert rec.reports[1].reason == "heartbeat_timeout"
        recv.stop()

    def test_recover_now_manual(self, tmp_path):
        sync = FakeSync(
            checkpoints={PRIVATE_CONV: "5"},
            listed=[{"conversation_id": PRIVATE_CONV}],
            recover_batches=[
                (
                    {"conversation_id": PRIVATE_CONV, "name": "阿明"},
                    [raw_text(server_message_id="3001")],
                )
            ],
        )
        recv, created, rec = make_receiver(tmp_path, sync)
        recv.start()
        assert wait_until(lambda: created)
        created[0].emit_open()
        assert wait_until(lambda: len(rec.reports) == 1)
        report = recv.recover_now()
        assert report is not None
        assert report.reason == "manual"
        assert report.recovered == 1
        assert report.gap_seconds == 0.0
        assert len(rec.reports) == 2
        recv.stop()
        assert recv.recover_now() is None

    def test_seed_error_and_recover_error_reports(self, tmp_path):
        sync = FakeSync(seed_error="boom")
        recv, created, rec = make_receiver(tmp_path, sync)
        recv.start()
        assert wait_until(lambda: created)
        created[0].emit_open()
        assert wait_until(lambda: len(rec.reports) == 1)
        rep = rec.reports[0]
        assert rep.ok is False
        assert rep.reason == "first_connect"
        assert "boom" in rep.note
        assert "没有完成" in rep.summary()
        assert recv.state() == "receiving"
        recv.stop()

        sync2 = FakeSync(checkpoints={PRIVATE_CONV: "5"}, recover_error="net down")
        recv2, created2, rec2 = make_receiver(tmp_path, sync2)
        recv2.start()
        assert wait_until(lambda: created2)
        created2[0].emit_open()
        assert wait_until(lambda: len(rec2.reports) == 1)
        rep2 = rec2.reports[0]
        assert rep2.ok is False
        assert "net down" in rep2.note
        recv2.stop()

    def test_reconnect_event_sets_reconnecting(self, tmp_path):
        sync = FakeSync()
        recv, created, rec = make_receiver(tmp_path, sync)
        recv.start()
        assert wait_until(lambda: created)
        created[0].on_status("reconnect", "attempt=1 1s backoff")
        assert recv.state() == "reconnecting"
        assert recv.snapshot()["reconnects"] == 1
        assert rec.statuses[-1].state == "reconnecting"
        recv.stop()

    def test_connect_error_counts_and_keeps_reason(self, tmp_path):
        sync = FakeSync()
        recv, created, rec = make_receiver(tmp_path, sync)
        recv.start()
        assert wait_until(lambda: created)
        created[0].emit_error("connection refused")
        assert recv.snapshot()["errors"] == 1
        assert recv.state() == "connecting"
        recv.stop()

    def test_stop_is_idempotent_and_reports_stopped(self, tmp_path):
        sync = FakeSync()
        recv, created, rec = make_receiver(tmp_path, sync)
        recv.stop()  # 未启动
        assert recv.state() == "stopped"
        assert recv.snapshot()["connected"] is False
        recv.start()
        assert wait_until(lambda: created)
        recv.stop()
        recv.stop()
        assert recv.state() == "stopped"
        assert created[0].stopped is True


# ============================================================
# 7. 来源适配器（账号状态机 + 登录控制）
# ============================================================


class FakeFlow:
    """假扫码流程：可配置二维码、是否需要验证码、结果或异常。"""

    def __init__(
        self,
        waiter,
        on_qr,
        on_state,
        *,
        qr=None,
        result=None,
        error=None,
        need_code=False,
        gate=None,
        scanned=False,
        emit_qr=True,
    ):
        self.waiter = waiter
        self.on_qr = on_qr
        self.on_state = on_state
        self.qr = qr or {"qrcodeBase64": "QUJD", "qrcodeIndexUrl": "https://qr/x"}
        self.result = result
        self.error = error
        self.need_code = need_code
        self.gate = gate
        self.scanned = scanned
        self.emit_qr = emit_qr
        self.received_code = ""
        self.login_calls = 0

    async def login(self):
        self.login_calls += 1
        if not self.emit_qr:
            if self.error is not None:
                raise self.error
            raise RuntimeError("no qr")
        self.on_qr(self.qr)
        self.on_state("pending", "等待扫码")
        if self.need_code:
            self.on_state("pending", "需要验证")
            code = await asyncio.to_thread(self.waiter.wait, "138****1234", "sms")
            if not code:
                raise RuntimeError("等待短信验证码超时")
            self.received_code = code
        if self.scanned:
            self.on_state("scanned", "已扫码，请在手机上确认登录")
        if self.gate is not None:
            await asyncio.to_thread(self.gate.wait, 5)
        if self.error is not None:
            raise self.error
        self.on_state("confirmed", "已确认登录")
        return self.result


def make_source(tmp_path, listener=None, *, flows=None, result=None, error=None, need_code=False, gate=None, scanned=False, qr=None, sync=None, emit_qr=True, **overrides):
    rec = listener or Recorder()
    flows = flows if flows is not None else []
    receivers: list[FakeReceiver] = []

    def receiver_factory(**kwargs):
        r = FakeReceiver(**kwargs)
        receivers.append(r)
        return r

    def login_factory(gen):
        flow = FakeFlow(
            source._waiter,
            lambda info: source._on_qr_info(info, gen),
            lambda state, detail: source._on_login_state(state, detail, gen),
            qr=qr,
            result=result,
            error=error,
            need_code=need_code,
            gate=gate,
            scanned=scanned,
            emit_qr=emit_qr,
        )
        flows.append(flow)
        return flow

    defaults = dict(
        login_flow_factory=login_factory,
        receiver_factory=receiver_factory,
        http_factory=lambda: object(),
        client_factory=lambda http, did: object(),
        sync_factory=lambda data_dir, **kw: (sync if sync is not None else FakeSync(**kw)),
        watchdog_interval=3600,
        clock=lambda: 1000.0,
    )
    defaults.update(overrides)
    source = DouyinSourceImpl(str(tmp_path), rec, **defaults)
    return source, rec, receivers, flows


def save_session(tmp_path, **overrides):
    data = {
        "cookie_str": "sessionid=s1; uid_tt=9",
        "uid": "3001",
        "sec_uid": "MS4w",
        "device_id": "1234567890",
        "nickname": "搬运小号",
        "avatar": "http://a.png",
    }
    data.update(overrides)
    SessionStore(str(tmp_path)).save(data)
    return data


class TestSource:
    def test_start_without_session_needs_login(self, tmp_path):
        source, rec, receivers, _ = make_source(tmp_path)
        source.start()
        st = source.status()
        assert st.state == "needs_login"
        assert st.nickname == ""
        assert "扫码" in st.last_error
        assert rec.statuses[-1].state == "needs_login"
        assert receivers == []
        source.stop()
        assert source.status().state == "stopped"

    def test_start_with_saved_session_starts_receiver(self, tmp_path):
        save_session(tmp_path)
        source, rec, receivers, _ = make_source(tmp_path)
        source.start()
        st = source.status()
        assert st.state == "online"
        assert st.nickname == "搬运小号"
        assert st.avatar == "http://a.png"
        assert wait_until(lambda: len(receivers) == 1)
        ws = receivers[0]
        assert ws.kwargs["cookie_str"] == "sessionid=s1; uid_tt=9"
        assert ws.kwargs["device_id"] == "1234567890"
        ws.emit_open()
        assert wait_until(lambda: any(s.state == "online" for s in rec.statuses))
        ws.emit_close(4011)
        assert wait_until(lambda: source.status().state == "needs_login")
        assert "重新扫码" in source.status().last_error
        source.stop()

    def test_request_qr_then_submit_mfa_then_online(self, tmp_path):
        result = LoginResult(
            cookie_str="sessionid=s2; uid_tt=9",
            uid="3001",
            sec_uid="MS4w",
            device_id="1234567890",
            profile={"nickname": "搬运小号", "avatar": "http://a.png"},
        )
        source, rec, receivers, flows = make_source(
            tmp_path, result=result, need_code=True, scanned=True
        )
        source.start()
        qr = source.request_qr()
        assert qr.state in ("pending", "scanned")
        assert qr.image_base64 == "QUJD"
        assert qr.url == "https://qr/x"
        assert qr.expires_at == 1000.0 + 300.0
        assert source.status().state == "logging_in"

        assert wait_until(lambda: source.status().mfa_waiting)
        st = source.status()
        assert st.mfa_mobile == "138****1234"
        assert source.submit_mfa("654321") is True
        assert source.submit_mfa("654321") is False  # 已不在等待

        assert wait_until(lambda: source.status().state == "online")
        assert flows[0].received_code == "654321"
        assert flows[0].login_calls == 1
        st = source.status()
        assert st.nickname == "搬运小号"
        assert st.mfa_waiting is False
        assert st.last_error == ""

        saved = SessionStore(str(tmp_path)).load()
        assert saved is not None
        assert saved["cookie_str"] == "sessionid=s2; uid_tt=9"
        assert saved["nickname"] == "搬运小号"
        assert saved["uid"] == "3001"

        assert wait_until(lambda: len(receivers) == 1)
        receivers[0].emit_open()
        assert wait_until(lambda: any(s.state == "online" for s in rec.statuses))
        source.stop()

    def test_request_qr_reuses_pending_qr(self, tmp_path):
        gate = threading.Event()
        result = LoginResult(cookie_str="sessionid=s3", uid="3001", profile={"nickname": "小号"})
        source, rec, receivers, flows = make_source(
            tmp_path, result=result, gate=gate, scanned=True
        )
        source.start()
        first = source.request_qr()
        second = source.request_qr()
        assert first.image_base64 == second.image_base64 == "QUJD"
        assert len(flows) == 1
        gate.set()
        assert wait_until(lambda: source.status().state == "online")
        source.stop()

    def test_request_qr_failure_sets_expired(self, tmp_path):
        source, rec, receivers, flows = make_source(
            tmp_path, error=RuntimeError("QR code expired"), emit_qr=False
        )
        source.start()
        qr = source.request_qr()
        assert qr.state == "expired"
        assert qr.detail == "二维码已过期，请重新获取"
        st = source.status()
        assert st.state == "needs_login"
        assert st.last_error == "二维码已过期，请重新获取"
        assert receivers == []
        assert SessionStore(str(tmp_path)).load() is None
        source.stop()

    def test_request_qr_failure_generic_message(self, tmp_path):
        source, rec, receivers, flows = make_source(
            tmp_path, error=RuntimeError("boom"), emit_qr=False
        )
        source.start()
        qr = source.request_qr()
        assert qr.state == "failed"
        assert "登录没有成功" in qr.detail
        assert source.status().state == "needs_login"
        source.stop()

    def test_logout_clears_session_and_stops_receiver(self, tmp_path):
        save_session(tmp_path)
        source, rec, receivers, _ = make_source(tmp_path)
        source.start()
        assert wait_until(lambda: len(receivers) == 1)
        ws = receivers[0]
        source.logout()
        assert source.status().state == "stopped"
        assert source.status().nickname == ""
        assert SessionStore(str(tmp_path)).load() is None
        assert ws.stopped is True
        source.stop()

    def test_stop_marks_stopped_and_receiver_stopped(self, tmp_path):
        save_session(tmp_path)
        source, rec, receivers, _ = make_source(tmp_path)
        source.start()
        assert wait_until(lambda: len(receivers) == 1)
        ws = receivers[0]
        source.stop()
        assert source.status().state == "stopped"
        assert ws.stopped is True
        source.start()  # 会话仍在，可重新启动
        assert source.status().state == "online"
        assert wait_until(lambda: len(receivers) == 2)
        source.stop()

    def test_recover_now_delegates_to_receiver(self, tmp_path):
        save_session(tmp_path)
        sync = FakeSync(
            listed=[{"conversation_id": PRIVATE_CONV}],
            recover_batches=[
                (
                    {"conversation_id": PRIVATE_CONV, "name": "阿明"},
                    [raw_text(server_message_id="4001")],
                )
            ],
        )
        source, rec, receivers, _ = make_source(tmp_path, sync=sync)
        assert source.recover_now() is None  # 尚未启动
        source.start()
        assert wait_until(lambda: len(receivers) == 1)
        ws = receivers[0]
        ws.emit_open()
        assert wait_until(lambda: len(rec.reports) == 1)
        report = source.recover_now()
        assert report is not None
        assert report.reason == "manual"
        assert report.recovered == 1
        assert len(rec.reports) == 2
        source.stop()

    def test_messages_flow_to_listener(self, tmp_path):
        save_session(tmp_path)
        source, rec, receivers, _ = make_source(tmp_path)
        source.start()
        assert wait_until(lambda: len(receivers) == 1)
        ws = receivers[0]
        ws.emit_open()
        assert wait_until(lambda: len(rec.reports) == 1)
        ws.emit_raw(raw_text(server_message_id="5001"))
        assert wait_until(lambda: len(rec.messages) == 1)
        assert rec.messages[0].id == f"{PRIVATE_CONV}:5001"
        assert rec.messages[0].source.chat_id == "2001"
        source.stop()

    def test_bind_listener(self, tmp_path):
        save_session(tmp_path)
        source, rec, receivers, _ = make_source(tmp_path, listener=None)
        # make_source 默认创建了 rec；这里用 bind 覆盖为空以外的监听器
        other = Recorder()
        source.bind(other)
        source.start()
        assert wait_until(lambda: len(other.statuses) >= 1)
        assert other.statuses[-1].state == "online"
        source.stop()

    def test_source_implements_port(self, tmp_path):
        from douyin_mover.douyin.ports import DouyinSource

        source, rec, receivers, _ = make_source(tmp_path)
        assert isinstance(source, DouyinSource)

    def test_detector_injected(self, tmp_path):
        save_session(tmp_path)
        det = AuthFailureDetector(close_codes=[1000], keywords=[])
        source, rec, receivers, _ = make_source(tmp_path, detector=det)
        source.start()
        assert wait_until(lambda: len(receivers) == 1)
        ws = receivers[0]
        ws.emit_open()
        assert wait_until(lambda: any(s.state == "online" for s in rec.statuses))
        ws.emit_close(1000)
        assert wait_until(lambda: source.status().state == "needs_login")
        source.stop()


# ============================================================
# 8. 昵称解析
# ============================================================


class TestNameResolver:
    def test_friends_and_groups_cache_files(self, tmp_path):
        (tmp_path / "friends_cache.json").write_text(
            json.dumps(
                {
                    "friends": [
                        {"uid": "2001", "nickname": "阿明", "remark_name": "明哥"},
                        {"uid": "2002", "nickname": "小李", "remark_name": ""},
                        {"uid": "", "nickname": "无效"},
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (tmp_path / "groups_cache.json").write_text(
            json.dumps({"groups": [{"group_id": "9001", "name": "福利群"}]}, ensure_ascii=False),
            encoding="utf-8",
        )
        resolver = NameResolver(str(tmp_path), lambda: None, lambda: "")
        assert resolver.nickname("2001") == "明哥"
        assert resolver.nickname("2002") == "小李"
        assert resolver.nickname("9999") == ""
        assert resolver.chat_name("9001", "group") == "福利群"
        assert resolver.chat_name("9001", "private") == ""
        assert resolver.chat_name("2001", "private") == "明哥"
        assert resolver.chat_name("", "group") == ""

    def test_remember_and_missing_files(self, tmp_path):
        resolver = NameResolver(str(tmp_path), lambda: None, lambda: "")
        assert resolver.nickname("2001") == ""
        assert resolver.chat_name("9001", "group") == ""
        resolver.remember_friend("2001", "阿明")
        resolver.remember_group("9001", "福利群")
        assert resolver.nickname("2001") == "阿明"
        assert resolver.chat_name("9001", "group") == "福利群"

    def test_network_lookup_by_sec_uid_with_fake_http(self, tmp_path, monkeypatch):
        calls = []

        def fake_fetch(http, device_id, guid, sec_uids, cache, timeout=15):
            calls.append((device_id, sec_uids, timeout))
            return {s: {"uid": "1", "nickname": "网络昵称", "avatar": ""} for s in sec_uids}

        monkeypatch.setattr("douyin_mover.douyin.names.fetch_user_info", fake_fetch)
        resolver = NameResolver(str(tmp_path), lambda: "HTTP", lambda: "123456", network_timeout=4)
        assert resolver.nickname("1", "MS4wSEC") == "网络昵称"
        assert calls == [("123456", ["MS4wSEC"], 4.0)]
        # 没有 sec_uid 或没有 http 时不联网
        assert resolver.nickname("1") == ""
        resolver2 = NameResolver(str(tmp_path), lambda: None, lambda: "123456")
        assert resolver2.nickname("1", "MS4wSEC") == ""

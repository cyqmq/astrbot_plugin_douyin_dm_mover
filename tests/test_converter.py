"""DouyinConverter 单元测试：msg_type 映射、单聊/群聊解析、昵称与时间戳。"""
from __future__ import annotations

import time

import pytest

from tests.helpers import MessageType  # 导入即安装 astrbot 桩
from dyf_gateway.douyin.converter import DouyinConverter


def _conv(self_uid=3001, nickname_provider=None):
    """构造转换器：self_uid 固定返回，昵称回调可选。"""
    return DouyinConverter(lambda: self_uid, nickname_provider)


def _raw(**overrides):
    """构造最小单聊文本原始帧。"""
    data = {
        "message_type": 7,
        "content": {"text": "hello"},
        "conversation_id": "0:1:2001:3001",
        "sender": 2001,
        "server_message_id": "1001",
    }
    data.update(overrides)
    return data


class TestTextAndUnknown:
    def test_msg_type_7_text_and_extra_fields(self):
        raw = _raw(content={"text": "你好世界", "name": "小明", "extra": 123})
        msg = _conv(3001).convert(raw)
        assert msg is not None
        assert msg.type is MessageType.TEXT
        assert msg.text == "你好世界"
        assert msg.media_urls == []
        assert msg.card is None
        assert msg.peer_id == "2001"
        assert msg.peer_name == "小明"
        assert msg.conversation_type == 1
        assert msg.group_id is None
        assert msg.sender_id == "2001"
        assert msg.message_id == "1001"
        assert msg.source_platform == "douyin"
        assert msg.raw is raw

    def test_msg_type_7_missing_text_defaults_empty(self):
        msg = _conv(3001).convert(_raw(content={}))
        assert msg is not None
        assert msg.type is MessageType.TEXT
        assert msg.text == ""

    def test_outgoing_when_sender_equals_self(self):
        msg = _conv(3001).convert(_raw(sender=3001, conversation_id="0:1:2001:3001"))
        assert msg is not None
        assert msg.peer_id == "2001"
        assert msg.is_outgoing is True

        msg_in = _conv(3001).convert(_raw(sender=2001))
        assert msg_in is not None
        assert msg_in.is_outgoing is False

    @pytest.mark.parametrize("msg_type", [50001, 50002])
    def test_skip_types_return_none(self, msg_type):
        assert _conv(3001).convert(_raw(message_type=msg_type)) is None

    @pytest.mark.parametrize("msg_type", [999, 0, 88])
    def test_unknown_type_is_other_and_keeps_text(self, msg_type):
        msg = _conv(3001).convert(_raw(message_type=msg_type, content={"text": "未知内容"}))
        assert msg is not None
        assert msg.type is MessageType.OTHER
        assert msg.text == "未知内容"
        assert msg.media_urls == []
        assert msg.card is None

    def test_unknown_type_without_content_text(self):
        msg = _conv(3001).convert({"message_type": 999, "conversation_id": "0:1:2001:3001"})
        assert msg is not None
        assert msg.type is MessageType.OTHER
        assert msg.text == ""


class TestVideoCard:
    def test_msg_type_8_video_card_title_link_and_cover(self):
        content = {
            "itemId": "7123456789",
            "content_title": "视频标题",
            "author": "作者",
            "cover_url": {"url_list": ["https://cover/1.jpg", "https://cover/2.jpg"]},
        }
        msg = _conv(3001).convert(_raw(message_type=8, content=content))
        assert msg is not None
        assert msg.type is MessageType.VIDEO_CARD
        assert "视频标题" in msg.text
        assert "https://www.douyin.com/video/7123456789" in msg.text
        assert msg.media_urls == ["https://cover/1.jpg"]
        assert msg.card is content
        assert msg.card["itemId"] == "7123456789"

    def test_msg_type_8_cover_url_fallback_and_item_id(self):
        content = {"item_id": "999", "desc": "描述文案", "coverUrl": "https://cover/direct.jpg"}
        msg = _conv(3001).convert(_raw(message_type=8, content=content))
        assert msg is not None
        assert msg.type is MessageType.VIDEO_CARD
        assert "描述文案" in msg.text
        assert "https://www.douyin.com/video/999" in msg.text
        assert msg.media_urls == ["https://cover/direct.jpg"]

    def test_msg_type_8_without_item_id_has_no_broken_link(self):
        content = {"content_title": "只有标题"}
        msg = _conv(3001).convert(_raw(message_type=8, content=content))
        assert msg is not None
        assert msg.type is MessageType.VIDEO_CARD
        assert msg.text == "只有标题"
        assert "douyin.com/video" not in msg.text
        assert msg.media_urls == []

    def test_msg_type_8_default_title(self):
        msg = _conv(3001).convert(_raw(message_type=8, content={"itemId": "1"}))
        assert msg is not None
        assert msg.text == "抖音视频\nhttps://www.douyin.com/video/1"


class TestImageEmojiVoice:
    def test_msg_type_27_prefers_origin_url_list(self):
        content = {
            "resource_url": {
                "origin_url_list": ["https://img/origin.jpg"],
                "url_list": ["https://img/fallback.jpg"],
            }
        }
        msg = _conv(3001).convert(_raw(message_type=27, content=content))
        assert msg is not None
        assert msg.type is MessageType.IMAGE
        assert msg.media_urls == ["https://img/origin.jpg"]
        assert msg.text == ""
        assert msg.card is None

    def test_msg_type_27_falls_back_to_url_list_and_filters_empty(self):
        content = {"resource_url": {"origin_url_list": [], "url_list": ["", "https://img/a.jpg", None, "https://img/b.jpg"]}}
        msg = _conv(3001).convert(_raw(message_type=27, content=content))
        assert msg is not None
        assert msg.type is MessageType.IMAGE
        assert msg.media_urls == ["https://img/a.jpg", "https://img/b.jpg"]

    def test_msg_type_27_all_empty_urls(self):
        content = {"resource_url": {"url_list": ["", None]}}
        msg = _conv(3001).convert(_raw(message_type=27, content=content))
        assert msg is not None
        assert msg.type is MessageType.IMAGE
        assert msg.media_urls == []

    @pytest.mark.parametrize("resource_url", [None, "bad", ["x"], 123])
    def test_msg_type_27_invalid_resource_url_is_safe(self, resource_url):
        # 回归：resource_url 为 None/非 dict 时不再抛 AttributeError，安全返回空媒体
        content = {"resource_url": resource_url}
        msg = _conv(3001).convert(_raw(message_type=27, content=content))
        assert msg is not None
        assert msg.type is MessageType.IMAGE
        assert msg.media_urls == []

    def test_msg_type_27_missing_resource_url_is_safe(self):
        msg = _conv(3001).convert(_raw(message_type=27, content={"text": "无资源字段"}))
        assert msg is not None
        assert msg.type is MessageType.IMAGE
        assert msg.media_urls == []

    def test_msg_type_27_single_string_url_field(self):
        content = {"resource_url": {"url_list": "https://img/single.jpg"}}
        msg = _conv(3001).convert(_raw(message_type=27, content=content))
        assert msg is not None
        assert msg.type is MessageType.IMAGE
        assert msg.media_urls == ["https://img/single.jpg"]

    def test_msg_type_5_emoji_url_from_dict(self):
        content = {"url": {"url_list": ["https://emoji/a.gif"]}}
        msg = _conv(3001).convert(_raw(message_type=5, content=content))
        assert msg is not None
        assert msg.type is MessageType.EMOJI
        assert msg.media_urls == ["https://emoji/a.gif"]

    def test_msg_type_5_emoji_url_list_on_content(self):
        content = {"url_list": ["https://emoji/b.gif"]}
        msg = _conv(3001).convert(_raw(message_type=5, content=content))
        assert msg is not None
        assert msg.type is MessageType.EMOJI
        assert msg.media_urls == ["https://emoji/b.gif"]

    def test_msg_type_5_emoji_plain_string_url(self):
        # 回归：content["url"] 为纯字符串 URL 时 _first_url 也能取到
        content = {"url": "https://emoji/plain.gif"}
        msg = _conv(3001).convert(_raw(message_type=5, content=content))
        assert msg is not None
        assert msg.type is MessageType.EMOJI
        assert msg.media_urls == ["https://emoji/plain.gif"]

    def test_msg_type_17_voice_url(self):
        content = {"resource_url": {"url_list": ["https://voice/a.silk"]}}
        msg = _conv(3001).convert(_raw(message_type=17, content=content))
        assert msg is not None
        assert msg.type is MessageType.VOICE
        assert msg.media_urls == ["https://voice/a.silk"]

    def test_msg_type_17_voice_single_url_field(self):
        content = {"resource_url": {"url": "https://voice/b.silk"}}
        msg = _conv(3001).convert(_raw(message_type=17, content=content))
        assert msg is not None
        assert msg.type is MessageType.VOICE
        assert msg.media_urls == ["https://voice/b.silk"]

    def test_msg_type_17_voice_plain_string_resource_url(self):
        content = {"resource_url": "https://voice/c.silk"}
        msg = _conv(3001).convert(_raw(message_type=17, content=content))
        assert msg is not None
        assert msg.type is MessageType.VOICE
        assert msg.media_urls == ["https://voice/c.silk"]


class TestAlbumShare:
    @pytest.mark.parametrize("msg_type", [77, 110])
    def test_album_with_share_item_id(self, msg_type):
        content = {"text": "图集说明", "images": ["https://img/1.jpg"]}
        raw = _raw(message_type=msg_type, content=content, share_item_id="987654321")
        msg = _conv(3001).convert(raw)
        assert msg is not None
        assert msg.type is MessageType.IMAGE
        assert msg.text == "分享"
        assert msg.card is not None
        assert msg.card["share_item_id"] == "987654321"
        assert msg.card["text"] == "图集说明"
        # card 是 content 的副本，不污染原始 content
        assert "share_item_id" not in content

    @pytest.mark.parametrize("msg_type", [77, 110])
    def test_album_without_share_item_id_is_other(self, msg_type):
        raw = _raw(message_type=msg_type, content={"text": "无分享 id"})
        msg = _conv(3001).convert(raw)
        assert msg is not None
        assert msg.type is MessageType.OTHER
        assert msg.text == ""
        assert msg.card is None


class TestPeerAndGroup:
    def test_single_chat_peer_is_other_uid(self):
        # self_uid=3001 → 对端为 2001
        msg = _conv(3001).convert(_raw(conversation_id="0:1:2001:3001", sender=2001))
        assert msg is not None
        assert msg.peer_id == "2001"
        assert msg.conversation_type == 1
        assert msg.group_id is None

        # self_uid 在 a 位时 → 对端为 b
        msg2 = _conv(2001).convert(_raw(conversation_id="0:1:2001:3001", sender=2001))
        assert msg2 is not None
        assert msg2.peer_id == "3001"
        assert msg2.is_outgoing is True

    def test_single_chat_sender_fallback_when_self_uid_none(self):
        msg = _conv(None).convert(_raw(conversation_id="0:1:2001:3001", sender=2001))
        assert msg is not None
        assert msg.peer_id == "2001"
        assert msg.is_outgoing is False

    def test_single_chat_sender_fallback_on_bad_conversation_id(self):
        msg = _conv(3001).convert(_raw(conversation_id="bad-conv", sender=2001))
        assert msg is not None
        assert msg.conversation_type == 1
        assert msg.peer_id == "2001"

    def test_single_chat_no_sender_no_peer(self):
        msg = _conv(None).convert(
            {"message_type": 7, "content": {"text": "x"}, "conversation_id": "0:1:2001:3001"}
        )
        assert msg is not None
        assert msg.peer_id is None
        assert msg.peer_name == ""
        assert msg.sender_id is None

    def test_group_chat_numeric_conversation_id(self):
        raw = _raw(conversation_id="8888", sender=5002)
        msg = _conv(3001).convert(raw)
        assert msg is not None
        assert msg.conversation_type == 2
        assert msg.group_id == "8888"
        assert msg.peer_id == "5002"
        assert msg.sender_id == "5002"
        assert msg.is_outgoing is False

    def test_group_chat_outgoing_member(self):
        msg = _conv(3001).convert(_raw(conversation_id="8888", sender=3001))
        assert msg is not None
        assert msg.conversation_type == 2
        assert msg.group_id == "8888"
        assert msg.peer_id == "3001"
        assert msg.is_outgoing is True


class TestPeerName:
    def test_content_name_preferred(self):
        calls = []

        def provider(uid, sec=None):
            calls.append((uid, sec))
            return "接口昵称"

        raw = _raw(content={"text": "hi", "name": "内容昵称"}, sender=2001)
        msg = _conv(3001, provider).convert(raw)
        assert msg is not None
        assert msg.peer_name == "内容昵称"
        assert calls == []

    def test_content_nick_name_when_name_missing(self):
        raw = _raw(content={"text": "hi", "nick_name": "内容昵称2"}, sender=2001)
        msg = _conv(3001).convert(raw)
        assert msg is not None
        assert msg.peer_name == "内容昵称2"

    def test_nickname_provider_two_args(self):
        calls = []

        def provider(uid, sec=None):
            calls.append((uid, sec))
            return "接口昵称"

        raw = _raw(content={"text": "hi"}, sender=2001, sender_sec_uid="MS4wLjAB")
        msg = _conv(3001, provider).convert(raw)
        assert msg is not None
        assert msg.peer_name == "接口昵称"
        assert calls == [(2001, "MS4wLjAB")]

    def test_nickname_provider_single_arg_compat(self):
        # 旧签名只接收一个参数：TypeError 后按单参重试
        msg = _conv(3001, lambda uid: f"单参-{uid}").convert(_raw(content={"text": "hi"}, sender=2001))
        assert msg is not None
        assert msg.peer_name == "单参-2001"

    def test_nickname_provider_raises_falls_back_to_peer_id(self):
        def provider(uid, sec=None):
            raise RuntimeError("nickname failed")

        msg = _conv(3001, provider).convert(_raw(content={"text": "hi"}, sender=2001))
        assert msg is not None
        assert msg.peer_name == "2001"

    def test_nickname_provider_empty_falls_back_to_peer_id(self):
        msg = _conv(3001, lambda uid, sec=None: None).convert(_raw(content={"text": "hi"}, sender=2001))
        assert msg is not None
        assert msg.peer_name == "2001"

    def test_no_provider_falls_back_to_peer_id(self):
        msg = _conv(3001).convert(_raw(content={"text": "hi"}, conversation_id="0:1:2001:3001", sender=2001))
        assert msg is not None
        assert msg.peer_name == "2001"

    def test_group_peer_name_falls_back_to_sender(self):
        msg = _conv(3001).convert(_raw(conversation_id="8888", content={"text": "hi"}, sender=5002))
        assert msg is not None
        assert msg.peer_name == "5002"


class TestTimestamp:
    def test_missing_time_falls_back_to_now(self):
        before = int(time.time())
        msg = _conv(3001).convert(_raw(content={"text": "hi"}))
        after = int(time.time())
        assert msg is not None
        assert before <= msg.timestamp <= after

    @pytest.mark.parametrize(
        "key,value,expected",
        [
            ("msg_time", 1700000000, 1700000000),
            ("msg_time", 1700000000123, 1700000000),
            ("create_time", 1700000001, 1700000001),
            ("create_time", 1700000001456, 1700000001),
            ("timestamp", 1700000002, 1700000002),
            ("msg_timestamp", 1700000003, 1700000003),
            ("msg_timestamp", 1700000003789, 1700000003),
        ],
    )
    def test_raw_time_seconds_or_milliseconds(self, key, value, expected):
        raw = _raw(content={"text": "hi"})
        raw[key] = value
        msg = _conv(3001).convert(raw)
        assert msg is not None
        assert msg.timestamp == expected

    def test_invalid_earlier_key_falls_through_to_next(self):
        raw = _raw(content={"text": "hi"})
        raw["msg_time"] = "not-a-number"
        raw["create_time"] = 0
        raw["timestamp"] = 1700000005
        msg = _conv(3001).convert(raw)
        assert msg is not None
        assert msg.timestamp == 1700000005

    def test_empty_msg_time_uses_create_time(self):
        raw = _raw(content={"text": "hi"})
        raw["msg_time"] = ""
        raw["create_time"] = 1700000006
        msg = _conv(3001).convert(raw)
        assert msg is not None
        assert msg.timestamp == 1700000006

"""peer.py 单元测试：会话类型判定、对端 uid 解析、是否本端发出。"""
from __future__ import annotations

import pytest

from tests.helpers import MessageType  # noqa: F401  # 导入即安装 astrbot 桩
from dyf_gateway.douyin.peer import is_outgoing, resolve_conv, resolve_peer


class TestResolveConv:
    def test_numeric_conversation_id_is_group(self):
        assert resolve_conv("8888") == (2, "8888")
        assert resolve_conv("1") == (2, "1")
        assert resolve_conv("1234567890123") == (2, "1234567890123")

    def test_c2c_conversation_id(self):
        assert resolve_conv("0:1:2001:3001") == (1, None)

    @pytest.mark.parametrize(
        "cid",
        ["", None, "abc", "12a", "0:1:2001:3001:extra", "0:1:2001:3001abc", " 8888", "8888 "],
    )
    def test_abnormal_or_unknown_falls_back_to_c2c(self, cid):
        assert resolve_conv(cid) == (1, None)


class TestResolvePeer:
    def test_self_is_b_returns_a(self):
        assert resolve_peer("0:1:2001:3001", 3001) == "2001"

    def test_self_is_a_returns_b(self):
        assert resolve_peer("0:1:2001:3001", 2001) == "3001"

    def test_self_uid_as_string(self):
        assert resolve_peer("0:1:2001:3001", "3001") == "2001"

    def test_both_equal_self_returns_none(self):
        assert resolve_peer("0:1:3001:3001", 3001) is None

    def test_self_uid_none_returns_none(self):
        assert resolve_peer("0:1:2001:3001", None) is None

    def test_self_uid_not_in_pair_returns_a(self):
        # 当前实现：a 与 self 不等时直接返回 a（不校验 b 是否等于 self）
        assert resolve_peer("0:1:2001:3001", 9999) == "2001"

    @pytest.mark.parametrize(
        "cid",
        [
            "",
            None,
            "8888",  # 纯数字为群聊，不是 c2c
            "0:1:2001",  # 少一段 uid
            "0:1:2001:3001:extra",  # 多一段
            "1:1:2001:3001",  # 前缀不是 0
            "0:x:2001:3001",  # 类型位非数字
            "0:1:abc:3001",  # uid 非数字
            "bad",
        ],
    )
    def test_abnormal_conversation_id_returns_none(self, cid):
        assert resolve_peer(cid, 3001) is None


class TestIsOutgoing:
    def test_sender_equals_self(self):
        assert is_outgoing(3001, 3001) is True

    def test_string_sender_equals_int_self(self):
        assert is_outgoing("3001", 3001) is True

    def test_sender_differs_from_self(self):
        assert is_outgoing(2001, 3001) is False

    def test_none_sender_or_self(self):
        assert is_outgoing(None, 3001) is False
        assert is_outgoing(3001, None) is False
        assert is_outgoing(None, None) is False

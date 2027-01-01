"""MessageSender 单元测试：target 归一化、投递成功/失败、markdown 与官方群目标判断。"""
from __future__ import annotations

import asyncio

import pytest

from tests.helpers import FakeContext, MessageChain, Plain
from dyf_core.message_sender import MessageSender, is_qq_official_group_target


class TestNormalizeTarget:
    @pytest.mark.parametrize(
        "target,expected",
        [
            ("", ("", None)),
            ("   ", ("", None)),
            ("aiocqhttp:GroupMessage:123", ("aiocqhttp:GroupMessage:123", "123")),
            ("qq:group:123", ("aiocqhttp:GroupMessage:123", "123")),
            ("123", ("aiocqhttp:GroupMessage:123", "123")),
            ("  qq:group:456  ", ("aiocqhttp:GroupMessage:456", "456")),
            ("qq_official:GroupMessage:789", ("qq_official:GroupMessage:789", "789")),
            # 非群聊/其他 origin 原样保留
            ("aiocqhttp:FriendMessage:123", ("aiocqhttp:FriendMessage:123", None)),
            ("telegram:Message:1", ("telegram:Message:1", None)),
            ("custom-origin", ("custom-origin", None)),
        ],
    )
    def test_normalize_target_default_adapter(self, target, expected):
        sender = MessageSender(FakeContext())
        assert sender.normalize_target(target) == expected

    def test_custom_qq_adapter_id(self):
        sender = MessageSender(FakeContext(), qq_adapter_id="qq_custom")
        assert sender.normalize_target("qq:group:123") == ("qq_custom:GroupMessage:123", "123")
        assert sender.normalize_target("123") == ("qq_custom:GroupMessage:123", "123")
        assert sender.normalize_target("aiocqhttp:GroupMessage:123") == (
            "aiocqhttp:GroupMessage:123",
            "123",
        )

    def test_empty_adapter_id_falls_back_to_aiocqhttp(self):
        sender = MessageSender(FakeContext(), qq_adapter_id="")
        assert sender.build_origin("123") == "aiocqhttp:GroupMessage:123"

    @pytest.mark.parametrize(
        "target",
        [
            "qq:group:",
            "qq:group:123:extra",
            "qq:group:abc",
            "qq:group: 123",
        ],
    )
    def test_invalid_qq_group_shorthand_returns_empty(self, target):
        # 回归：空群号/含额外冒号/非数字简写不构造畸形 origin，按空目标语义返回
        sender = MessageSender(FakeContext())
        assert sender.normalize_target(target) == ("", None)

    @pytest.mark.parametrize("target", ["qq:group:", "qq:group:123:extra"])
    def test_send_invalid_qq_group_shorthand_not_sent(self, target):
        ctx = FakeContext()
        sender = MessageSender(ctx)
        ok, err = asyncio.run(sender.send(target, MessageChain([Plain("x")])))
        assert ok is False
        assert err == "空目标"
        assert ctx.sent == []


class TestSend:
    def test_send_success_records_origin_and_chain(self):
        ctx = FakeContext()
        sender = MessageSender(ctx)
        chain = MessageChain([Plain("hello")])
        ok, err = asyncio.run(sender.send("qq:group:123", chain))
        assert (ok, err) == (True, "")
        assert ctx.sent == [("aiocqhttp:GroupMessage:123", chain)]
        assert chain._use_markdown is False

    def test_send_pure_group_number_normalizes_origin(self):
        ctx = FakeContext()
        sender = MessageSender(ctx)
        chain = MessageChain([Plain("hi")])
        assert asyncio.run(sender.send("456", chain)) == (True, "")
        assert ctx.sent[0][0] == "aiocqhttp:GroupMessage:456"

    def test_send_empty_target_returns_false(self):
        ctx = FakeContext()
        sender = MessageSender(ctx)
        ok, err = asyncio.run(sender.send("", MessageChain([Plain("hi")])))
        assert ok is False
        assert err == "空目标"
        assert ctx.sent == []

    def test_send_failure_returns_false_with_exception_info(self):
        ctx = FakeContext()
        ctx.fail_targets.add("aiocqhttp:GroupMessage:123")
        sender = MessageSender(ctx)
        chain = MessageChain([Plain("hello")])
        ok, err = asyncio.run(sender.send("qq:group:123", chain))
        assert ok is False
        assert isinstance(err, str)
        assert "send failed" in err
        assert "aiocqhttp:GroupMessage:123" in err
        assert ctx.sent == []

    def test_send_failure_with_empty_exception_message_exposes_type(self):
        class _SilentFailContext(FakeContext):
            async def send_message(self, origin, chain):
                raise RuntimeError

        sender = MessageSender(_SilentFailContext())
        ok, err = asyncio.run(sender.send("qq:group:123", MessageChain([Plain("x")])))
        assert ok is False
        assert err == "RuntimeError"


class TestMarkdown:
    def test_qq_official_with_markdown_enabled_sets_flag(self):
        ctx = FakeContext()
        sender = MessageSender(ctx, markdown_enabled=True)
        chain = MessageChain([Plain("hello")])
        ok, err = asyncio.run(sender.send("qq_official:GroupMessage:123", chain))
        assert (ok, err) == (True, "")
        assert chain._use_markdown is True
        assert ctx.sent == [("qq_official:GroupMessage:123", chain)]

    def test_qq_official_with_markdown_disabled_does_not_set_flag(self):
        ctx = FakeContext()
        sender = MessageSender(ctx, markdown_enabled=False)
        chain = MessageChain([Plain("hello")])
        assert asyncio.run(sender.send("qq_official:GroupMessage:123", chain)) == (True, "")
        assert chain._use_markdown is False

    def test_aiocqhttp_does_not_set_markdown_even_if_enabled(self):
        ctx = FakeContext()
        sender = MessageSender(ctx, markdown_enabled=True)
        chain = MessageChain([Plain("hello")])
        assert asyncio.run(sender.send("aiocqhttp:GroupMessage:123", chain)) == (True, "")
        assert chain._use_markdown is False

    def test_legacy_chain_without_use_markdown_still_sends(self):
        class _LegacyChain:
            pass

        ctx = FakeContext()
        sender = MessageSender(ctx, markdown_enabled=True)
        chain = _LegacyChain()
        ok, err = asyncio.run(sender.send("qq_official:GroupMessage:123", chain))
        assert (ok, err) == (True, "")
        assert ctx.sent == [("qq_official:GroupMessage:123", chain)]


class TestSendRawText:
    def test_send_raw_text_builds_single_plain_component(self):
        ctx = FakeContext()
        sender = MessageSender(ctx)
        ok, err = asyncio.run(sender.send_raw_text("qq:group:123", "纯文本内容"))
        assert (ok, err) == (True, "")
        assert len(ctx.sent) == 1
        origin, chain = ctx.sent[0]
        assert origin == "aiocqhttp:GroupMessage:123"
        assert len(chain.chain) == 1
        assert isinstance(chain.chain[0], Plain)
        assert chain.chain[0].text == "纯文本内容"
        assert chain._use_markdown is False

    def test_send_raw_text_to_qq_official_with_markdown(self):
        ctx = FakeContext()
        sender = MessageSender(ctx, markdown_enabled=True)
        ok, err = asyncio.run(sender.send_raw_text("qq_official:GroupMessage:123", "**md**"))
        assert (ok, err) == (True, "")
        assert ctx.sent[0][1]._use_markdown is True


class TestIsQqOfficialGroupTarget:
    @pytest.mark.parametrize(
        "target,expected",
        [
            ("qq_official:GroupMessage:1", True),
            ("qq_official:FriendMessage:1", False),
            ("aiocqhttp:GroupMessage:1", True),
            ("123", True),
            ("", True),  # 空串按当前实现放行（无适配器前缀）
            (None, True),
        ],
    )
    def test_targets(self, target, expected):
        assert is_qq_official_group_target(target) is expected

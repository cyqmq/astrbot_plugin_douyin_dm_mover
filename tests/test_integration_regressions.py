"""整合阶段回归：跨模块契约（序列化 video_url、单媒体尾批、payload 重试保真）。"""
from __future__ import annotations

import asyncio

from dyf_core.forward_manager import ForwardManager
from dyf_core.model import InboundMessage
from tests.helpers import FakeContext, Image, MessageChain, MessageType, Plain, make_config, make_msg


def _texts(chain: MessageChain) -> str:
    return "".join(getattr(c, "text", "") for c in chain.chain)


def test_inbound_roundtrip_preserves_video_url():
    msg = make_msg(
        type=MessageType.VIDEO_CARD,
        text="标题",
        card={"itemId": "123", "title": "标题"},
        video_url="https://v.example/play.mp4",
    )
    restored = InboundMessage.from_dict(msg.to_dict())
    assert restored.video_url == "https://v.example/play.mp4"
    assert restored.card == msg.card


def _image_msg(n: int, **overrides):
    data = {
        "type": MessageType.IMAGE,
        "text": "图集",
        "media_urls": [f"https://img.example/{i}.jpg" for i in range(n)],
        "message_id": "img-1",
        "conversation_id": "0:1:2001:3001",
        "peer_id": "2001",
    }
    data.update(overrides)
    return make_msg(**data)


def test_media_batch_trailing_single_media_sent():
    ctx = FakeContext()
    cfg = make_config(
        max_media_per_batch=2,
        markdown_enabled=False,
        routes=[{"name": "img", "match": {"types": ["image"]}, "target": "qq:group:123"}],
    )
    fm = ForwardManager(ctx, cfg)
    report = asyncio.run(fm.handle(_image_msg(5)))
    assert report.ok_count == 3
    assert len(ctx.sent) == 3
    counts = [sum(isinstance(c, Image) for c in chain.chain) for _, chain in ctx.sent]
    assert counts == [2, 2, 1]
    # 仅首批带 header 文本；后续批纯媒体
    assert _texts(ctx.sent[0][1]).strip() != ""
    assert _texts(ctx.sent[1][1]) == ""
    assert _texts(ctx.sent[2][1]) == ""


def test_retry_payload_template_keeps_video_url_snapshot():
    ctx = FakeContext()
    tpl = {
        "id": "tpl-v",
        "name": "视频模板",
        "msg_type": "markdown",
        "blocks": [{"type": "text", "data": {"text": "看视频 {title} {video_url}"}}],
    }
    cfg = make_config(
        markdown_enabled=True,
        card_enabled=False,
        templates=[tpl],
        routes=[
            {
                "name": "video",
                "match": {"types": ["video_card"]},
                "targets": ["qq:group:123"],
                "tgt_cards": {"qq:group:123": "tcard1"},
            }
        ],
        template_cards=[{"id": "tcard1", "enabled": True, "templates": ["视频模板"]}],
    )
    fm = ForwardManager(ctx, cfg)
    msg = make_msg(
        type=MessageType.VIDEO_CARD,
        text="",
        peer_name="老王",
        card={"itemId": "555", "title": "标题", "_jump_url": "https://www.douyin.com/video/555"},
        video_url="https://v.example/555.mp4",
        message_id="v-555",
    )
    origin = "aiocqhttp:GroupMessage:123"
    ctx.fail_targets.add(origin)

    report = asyncio.run(fm.handle(msg))
    assert report.fail_count == 1
    failed = fm.cache.get_failed()
    assert len(failed) == 1
    item = failed[0]["payload"]["items"][0]
    assert item["kind"] == "template"
    assert item["tpl"]["name"] == "视频模板"

    # 配置里模板已被删除，重试仍按 payload 快照渲染，且 video_url 不丢
    fm.config["templates"] = []
    ctx.fail_targets.clear()
    asyncio.run(fm.retry.retry_failed())

    assert len(ctx.sent) == 1
    sent_origin, chain = ctx.sent[0]
    assert sent_origin == origin
    text = _texts(chain)
    assert "看视频 标题 https://v.example/555.mp4" in text
    assert fm.cache.get_failed() == []


def test_retry_payload_default_single_media_after_batch_failure():
    """第一批成功、第二批失败 → payload 仅含剩余批；重试只补发剩余批，不重发第一批。"""
    ctx = FakeContext()
    cfg = make_config(
        max_media_per_batch=2,
        markdown_enabled=False,
        routes=[{"name": "img", "match": {"types": ["image"]}, "target": "qq:group:123"}],
    )
    fm = ForwardManager(ctx, cfg)
    origin = "aiocqhttp:GroupMessage:123"
    # 第一次发送成功，之后失败（第二批失败）
    ctx.failures_left[origin] = 0

    calls = {"n": 0}
    orig_send = ctx.send_message

    async def flaky_send(o, chain):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("boom")
        await orig_send(o, chain)

    ctx.send_message = flaky_send  # type: ignore[method-assign]

    msg = _image_msg(5, message_id="img-flaky")
    report = asyncio.run(fm.handle(msg))
    assert report.ok_count == 1 and report.fail_count == 1
    failed = fm.cache.get_failed()
    assert len(failed) == 1
    payload = failed[0]["payload"]
    # 剩余 items：失败的当前批(skip=0) + 后续批（共 2 项），不含已成功的第一批
    assert [it["media"] for it in payload["items"]] == [
        ["https://img.example/2.jpg", "https://img.example/3.jpg"],
        ["https://img.example/4.jpg"],
    ]
    assert payload["items"][0]["with_text"] is False

    # 恢复发送并重试：只补发 2 批（第二批 2 张 + 第三批 1 张），第一批不重复
    ctx.send_message = orig_send  # type: ignore[method-assign]
    ctx.failures_left.clear()
    before = len(ctx.sent)
    asyncio.run(fm.retry.retry_failed())
    assert len(ctx.sent) - before == 2
    new_counts = [sum(isinstance(c, Image) for c in ch.chain) for _, ch in ctx.sent[before:]]
    assert new_counts == [2, 1]
    assert fm.cache.get_failed() == []

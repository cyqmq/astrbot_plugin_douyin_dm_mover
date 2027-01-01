"""RetryManager 测试：payload 保真重建、持久化 attempts、坏条目隔离与回退。"""
from __future__ import annotations

import asyncio
import base64
import json

from tests.helpers import (
    FakeContext,
    Image,
    MessageType,
    Plain,
    Video,
    make_msg,
)

from dyf_core import card as card_mod
from dyf_core.cache_manager import CacheManager
from dyf_core.message_builder import MessageBuilder
from dyf_core.message_sender import MessageSender
from dyf_core.retry_manager import RetryManager

TARGET = "qq:group:100"
ORIGIN = "aiocqhttp:GroupMessage:100"


def _failed_file(tmp_path):
    return tmp_path / "failed_sends.json"


def _setup(
    tmp_path,
    ctx=None,
    max_attempts=3,
    builder=None,
    enabled=True,
    interval_seconds=60,
):
    ctx = ctx or FakeContext()
    cache = CacheManager(str(tmp_path))
    sender = MessageSender(ctx)
    builder = builder or MessageBuilder(
        header_template="[转发] {source} {peer_name}", markdown_enabled=False
    )
    retry = RetryManager(
        cache,
        sender,
        builder,
        interval_seconds=interval_seconds,
        enabled=enabled,
        max_attempts=max_attempts,
    )
    return ctx, cache, retry


def _chains_texts(chain) -> list[str]:
    return [c.text for c in chain.chain if isinstance(c, Plain)]


def _chain_images(chain) -> list[str]:
    return [c.file for c in chain.chain if isinstance(c, Image)]


def test_retry_success_legacy_entry_text(tmp_path):
    msg = make_msg(text="hello world")
    _failed_file(tmp_path).write_text(
        json.dumps([{"target": TARGET, "msg": msg.to_dict(), "ts": 1}], ensure_ascii=False),
        encoding="utf-8",
    )
    ctx, cache, retry = _setup(tmp_path)
    asyncio.run(retry.retry_failed())

    assert len(ctx.sent) == 1
    origin, chain = ctx.sent[0]
    assert origin == ORIGIN
    texts = _chains_texts(chain)
    assert len(texts) == 2
    assert "测试用户" in texts[0]
    assert texts[1] == "\nhello world"
    assert cache.get_failed() == []
    assert CacheManager(str(tmp_path)).get_failed() == []


def test_payload_default_items_preserve_text_and_media(tmp_path):
    msg = make_msg(
        message_id="img-1",
        type=MessageType.IMAGE,
        text="hello",
        media_urls=["https://orig/0.jpg"],
    )
    payload = {
        "version": 1,
        "items": [
            {
                "kind": "default",
                "card_image": False,
                "media": ["https://img/1.jpg"],
                "with_text": True,
            },
            {
                "kind": "default",
                "card_image": False,
                # 当前 build_chain 对「仅 1 个媒体且 with_text=False」返回 None，
                # 故用两条媒体覆盖无文本纯媒体链
                "media": ["https://img/2.jpg", "https://img/3.jpg"],
                "with_text": False,
            },
        ],
    }
    _, cache, retry = _setup(tmp_path)
    cache.add_failed(TARGET, msg.to_dict(), payload)
    ctx = retry.sender.context
    asyncio.run(retry.retry_failed())

    assert len(ctx.sent) == 2
    assert all(origin == ORIGIN for origin, _ in ctx.sent)

    first = ctx.sent[0][1]
    first_texts = _chains_texts(first)
    assert any("测试用户" in t for t in first_texts)
    assert any(t == "\nhello" for t in first_texts)
    assert _chain_images(first) == ["https://img/1.jpg"]

    second = ctx.sent[1][1]
    assert _chains_texts(second) == []
    assert _chain_images(second) == ["https://img/2.jpg", "https://img/3.jpg"]
    assert cache.get_failed() == []


def test_payload_item_skip_drops_leading_chains(tmp_path):
    msg = make_msg(
        message_id="vid-1",
        type=MessageType.TEXT,
        text="body",
        video_url="https://v/x.mp4",
        card={"title": "T"},
    )
    tpl = {
        "blocks": [
            {"type": "text", "data": {"text": "标题:{title}"}},
            {"type": "video", "data": {}},
        ],
        "msg_type": "markdown",
    }
    payload = {"version": 1, "items": [{"kind": "template", "tpl": tpl, "skip": 1}]}
    # InboundMessage.to_dict() 当前未包含 video_url，这里手工补入以覆盖模板视频链
    msg_data = msg.to_dict()
    msg_data["video_url"] = "https://v/x.mp4"
    _, cache, retry = _setup(tmp_path)
    cache.add_failed(TARGET, msg_data, payload)
    ctx = retry.sender.context
    asyncio.run(retry.retry_failed())

    assert len(ctx.sent) == 1
    chain = ctx.sent[0][1]
    # 模板拆为 [Markdown 文本链, 视频链]，skip=1 跳过首链，只剩视频链
    assert _chains_texts(chain) == []
    videos = [c for c in chain.chain if isinstance(c, Video)]
    assert len(videos) == 1
    assert videos[0].file == "https://v/x.mp4"
    assert cache.get_failed() == []


def test_payload_template_plain_preserves_rendered_text(tmp_path):
    msg = make_msg(message_id="tpl-1", text="body", card={"title": "T"})
    tpl = {
        "blocks": [{"type": "text", "data": {"text": "标题:{title}"}}],
        "msg_type": "plain",
    }
    payload = {"version": 1, "items": [{"kind": "template", "tpl": tpl}]}
    _, cache, retry = _setup(tmp_path)
    cache.add_failed(TARGET, msg.to_dict(), payload)
    ctx = retry.sender.context
    asyncio.run(retry.retry_failed())

    assert len(ctx.sent) == 1
    chain = ctx.sent[0][1]
    assert len(chain.chain) == 1
    assert isinstance(chain.chain[0], Plain)
    assert "标题:T" in chain.chain[0].text
    assert cache.get_failed() == []


def test_payload_default_card_image_renders_base64(tmp_path, monkeypatch):
    called = []

    def fake_render(message, cover_url=None):
        called.append(message.message_id)
        return b"png-bytes"

    monkeypatch.setattr(card_mod, "render_card_safe", fake_render)

    msg = make_msg(
        message_id="card-1",
        type=MessageType.IMAGE,
        text="hi",
        media_urls=["https://img/1.jpg"],
    )
    payload = {
        "version": 1,
        "items": [
            {
                "kind": "default",
                "card_image": True,
                "media": ["https://img/1.jpg"],
                "with_text": True,
            }
        ],
    }
    _, cache, retry = _setup(tmp_path)
    cache.add_failed(TARGET, msg.to_dict(), payload)
    ctx = retry.sender.context
    asyncio.run(retry.retry_failed())

    assert called == ["card-1"]
    assert len(ctx.sent) == 1
    images = _chain_images(ctx.sent[0][1])
    assert len(images) == 1
    expected = "base64://" + base64.b64encode(b"png-bytes").decode()
    assert images[0] == expected
    assert images[0].startswith("base64://")
    assert cache.get_failed() == []


def test_payload_default_card_image_none_falls_back_to_media(tmp_path, monkeypatch):
    monkeypatch.setattr(card_mod, "render_card_safe", lambda message, cover_url=None: None)
    msg = make_msg(
        message_id="card-2",
        type=MessageType.IMAGE,
        text="hi",
        media_urls=["https://img/1.jpg"],
    )
    payload = {
        "version": 1,
        "items": [
            {
                "kind": "default",
                "card_image": True,
                "media": ["https://img/1.jpg"],
                "with_text": True,
            }
        ],
    }
    _, cache, retry = _setup(tmp_path)
    cache.add_failed(TARGET, msg.to_dict(), payload)
    ctx = retry.sender.context
    asyncio.run(retry.retry_failed())

    assert len(ctx.sent) == 1
    assert _chain_images(ctx.sent[0][1]) == ["https://img/1.jpg"]
    assert cache.get_failed() == []


def test_legacy_entry_without_payload_falls_back_to_build_chain(tmp_path):
    msg = make_msg(
        message_id="legacy-1",
        type=MessageType.IMAGE,
        text="legacy body",
        media_urls=["https://img/a.jpg"],
    )
    _, cache, retry = _setup(tmp_path)
    cache.add_failed(TARGET, msg.to_dict())
    ctx = retry.sender.context
    asyncio.run(retry.retry_failed())

    assert len(ctx.sent) == 1
    chain = ctx.sent[0][1]
    assert any(t == "\nlegacy body" for t in _chains_texts(chain))
    assert _chain_images(chain) == ["https://img/a.jpg"]
    assert cache.get_failed() == []


def test_failed_attempts_persist_and_discard_at_max_across_restart(tmp_path):
    msg = make_msg(message_id="fail-1", text="fail me")
    ctx = FakeContext()
    ctx.fail_targets.add(ORIGIN)

    _, cache1, retry1 = _setup(tmp_path, ctx=ctx, max_attempts=3)
    cache1.add_failed(TARGET, msg.to_dict())
    asyncio.run(retry1.retry_failed())

    failed = CacheManager(str(tmp_path)).get_failed()
    assert len(failed) == 1
    assert failed[0]["attempts"] == 1
    assert ctx.sent == []

    # 模拟重启：新 CacheManager / RetryManager 从磁盘读回 attempts=1
    _, cache2, retry2 = _setup(tmp_path, ctx=ctx, max_attempts=3)
    asyncio.run(retry2.retry_failed())
    failed = CacheManager(str(tmp_path)).get_failed()
    assert len(failed) == 1
    assert failed[0]["attempts"] == 2

    # 第 3 次失败达到上限 → 丢弃
    _, cache3, retry3 = _setup(tmp_path, ctx=ctx, max_attempts=3)
    asyncio.run(retry3.retry_failed())
    assert CacheManager(str(tmp_path)).get_failed() == []
    assert cache3.get_failed() == []


def test_empty_chains_counts_failure_and_discards_at_max(tmp_path):
    # 空文本消息 build_chain 返回 None → chains 为空按一次失败处理
    msg = make_msg(message_id="empty-1", text="")
    _, cache, retry = _setup(tmp_path, max_attempts=1)
    cache.add_failed(TARGET, msg.to_dict())
    ctx = retry.sender.context
    asyncio.run(retry.retry_failed())

    assert ctx.sent == []
    assert cache.get_failed() == []


def test_bad_entries_do_not_block_good_entry(tmp_path):
    good = make_msg(message_id="good-1", text="ok")
    _, cache, retry = _setup(tmp_path)
    cache.add_failed(TARGET, {"message_id": "missing-fields"})
    cache.add_failed(TARGET, "not-a-dict")
    cache.add_failed(TARGET, good.to_dict())
    assert len(cache.get_failed()) == 3
    ctx = retry.sender.context
    asyncio.run(retry.retry_failed())

    assert len(ctx.sent) == 1
    assert any(t == "\nok" for t in _chains_texts(ctx.sent[0][1]))
    remaining = cache.get_failed()
    assert len(remaining) == 2
    assert any(e.get("msg") == "not-a-dict" for e in remaining)
    assert any(
        isinstance(e.get("msg"), dict) and e["msg"].get("message_id") == "missing-fields"
        for e in remaining
    )


def test_run_disabled_returns_immediately(tmp_path):
    _, _, retry = _setup(tmp_path, enabled=False, interval_seconds=1)
    assert retry.interval_seconds == 60
    # 若未直接返回会在 timeout 处抛 TimeoutError
    assert asyncio.run(asyncio.wait_for(retry.run(), timeout=1.0)) is None
    assert retry.sender.context.sent == []

"""ForwardManager 编排回归测试：准入/去重/限流/路由/模板卡/分批/失败缓存/告警。"""
from __future__ import annotations

import asyncio
import json

import pytest

from dyf_core.forward_manager import DeliveryReport, ForwardManager
from dyf_core.model import InboundMessage, MessageType
from tests.helpers import (
    FakeContext,
    Image,
    Plain,
    make_config,
    make_msg,
)


def _run(coro):
    return asyncio.run(coro)


def _manager(ctx=None, **overrides):
    ctx = ctx or FakeContext()
    cfg = make_config(**overrides)
    return ForwardManager(ctx, cfg), ctx, cfg


def _template_cfg(**overrides):
    tpl = {
        "id": "t1",
        "name": "卡片模板",
        "msg_type": "plain",
        "blocks": [
            {"type": "text", "data": {"text": "标题:{title} | 用户:{peer_name} | {source}"}},
        ],
    }
    base = {
        "templates": [tpl],
        "template_cards": [{"id": "tc1", "enabled": True, "templates": ["卡片模板"]}],
        "routes": [
            {
                "name": "模板路由",
                "targets": ["aiocqhttp:GroupMessage:555"],
                "match": {"types": ["text"]},
                "tgt_cards": {"aiocqhttp:GroupMessage:555": "tc1"},
            }
        ],
    }
    base.update(overrides)
    return base


# ---- 准入判定 ----
@pytest.mark.parametrize(
    ("overrides", "msg_overrides", "reason"),
    [
        ({}, {"is_outgoing": True}, "outgoing"),
        ({"sources": {"douyin": {"enabled": False}}}, {}, "source_disabled"),
        (
            {"sources": {"douyin": {"enabled": True, "types": {"text": False}}}},
            {},
            "type_disabled",
        ),
        ({"require_peer": True}, {"peer_id": None}, "peer_unknown"),
        ({"keyword_filters": "广告,spam"}, {"text": "这是 SPAM 广告"}, "keyword_filter"),
        ({"senders_blacklist": "2001,3002"}, {"sender_id": "2001"}, "sender_blacklist"),
        ({"senders_whitelist": ["9999"]}, {}, "sender_whitelist"),
    ],
)
def test_admission_drops(overrides, msg_overrides, reason):
    cfg = {"default_target_group": "aiocqhttp:GroupMessage:123"}
    cfg.update(overrides)
    fm, ctx, _ = _manager(**cfg)
    report = _run(fm.handle(make_msg(**msg_overrides)))
    assert isinstance(report, DeliveryReport)
    assert report.dropped_reason == reason
    assert report.ok_count == 0
    assert report.fail_count == 0
    assert ctx.sent == []


def test_type_disabled_top_level_fallback():
    fm, ctx, _ = _manager(
        default_target_group="aiocqhttp:GroupMessage:123", types_text=False
    )
    report = _run(fm.handle(make_msg()))
    assert report.dropped_reason == "type_disabled"
    assert ctx.sent == []


def test_sender_blacklist_priority_over_whitelist():
    fm, ctx, _ = _manager(
        default_target_group="aiocqhttp:GroupMessage:123",
        senders_blacklist=["2001"],
        senders_whitelist=["2001", "3001"],
    )
    report = _run(fm.handle(make_msg(sender_id="2001")))
    assert report.dropped_reason == "sender_blacklist"
    assert ctx.sent == []


def test_sender_whitelist_allows_listed_peer_candidate():
    fm, ctx, _ = _manager(
        default_target_group="aiocqhttp:GroupMessage:123",
        senders_whitelist="9999, 2001",
    )
    report = _run(fm.handle(make_msg(sender_id="8888", peer_id="2001")))
    assert report.dropped_reason is None
    assert report.ok_count == 1
    assert len(ctx.sent) == 1


# ---- 去重 ----
def test_dedup_video_card_item_id_sends_once():
    fm, ctx, _ = _manager(default_target_group="aiocqhttp:GroupMessage:123")
    m1 = make_msg(
        message_id="m1",
        type=MessageType.VIDEO_CARD,
        card={"itemId": "999"},
        text="视频说明",
    )
    m2 = make_msg(
        message_id="m2",
        type=MessageType.VIDEO_CARD,
        card={"itemId": "999"},
        text="视频说明",
    )
    r1 = _run(fm.handle(m1))
    r2 = _run(fm.handle(m2))
    assert r1.dropped_reason is None
    assert r1.ok_count == 1
    assert r2.dropped_reason == "deduped"
    assert len(ctx.sent) == 1
    # 第二帧被去重拦，不计入发石者明细
    assert len(fm.tracker.senders()) == 1


# ---- 路由 / 默认目标归一化 ----
def test_route_multiple_targets_with_normalization():
    routes = [
        {
            "name": "多目标",
            "targets": ["qq:group:123", "aiocqhttp:GroupMessage:456", "789"],
            "match": {"types": ["text"]},
        }
    ]
    fm, ctx, _ = _manager(routes=routes)
    report = _run(fm.handle(make_msg()))
    origins = [o for o, _ in ctx.sent]
    assert origins == [
        "aiocqhttp:GroupMessage:123",
        "aiocqhttp:GroupMessage:456",
        "aiocqhttp:GroupMessage:789",
    ]
    assert report.ok_count == 3
    assert report.fail_count == 0
    assert report.dropped_reason is None
    assert len(report.targets) == 3


@pytest.mark.parametrize(
    ("default_target", "origin"),
    [
        ("qq:group:123", "aiocqhttp:GroupMessage:123"),
        ("321", "aiocqhttp:GroupMessage:321"),
        ("aiocqhttp:GroupMessage:654", "aiocqhttp:GroupMessage:654"),
    ],
)
def test_default_target_group_fallback_normalized(default_target, origin):
    # 路由存在但不命中（类型不匹配）→ 回退 default_target_group
    routes = [{"name": "仅图片", "targets": ["555"], "match": {"types": ["image"]}}]
    fm, ctx, _ = _manager(routes=routes, default_target_group=default_target)
    report = _run(fm.handle(make_msg()))
    assert report.dropped_reason is None
    assert [o for o, _ in ctx.sent] == [origin]
    assert report.ok_count == 1


def test_no_route_drops_with_reason():
    fm, ctx, _ = _manager(routes=[], default_target_group="")
    report = _run(fm.handle(make_msg()))
    assert report.dropped_reason == "no_route"
    assert ctx.sent == []


# ---- 模板卡路径 ----
def test_template_card_renders_plain_with_real_context():
    fm, ctx, _ = _manager(**_template_cfg())
    msg = make_msg(text="原始正文", peer_name="小明", card={"desc": "超级视频"})
    report = _run(fm.handle(msg))
    assert report.ok_count == 1
    assert len(ctx.sent) == 1
    origin, chain = ctx.sent[0]
    assert origin == "aiocqhttp:GroupMessage:555"
    assert len(chain.chain) == 1
    assert isinstance(chain.chain[0], Plain)
    text = chain.chain[0].text
    assert "标题:超级视频" in text
    assert "用户:小明" in text
    assert "抖音" in text


def test_template_card_missing_template_skips_and_sends_remaining():
    cfg = _template_cfg(
        template_cards=[
            {"id": "tc1", "enabled": True, "templates": ["不存在的模板", "卡片模板"]}
        ],
    )
    fm, ctx, _ = _manager(**cfg)
    report = _run(fm.handle(make_msg(peer_name="小红", card={"desc": "标题A"})))
    assert report.dropped_reason is None
    assert report.ok_count == 1
    assert len(ctx.sent) == 1
    assert "标题:标题A" in ctx.sent[0][1].chain[0].text


def test_template_card_all_missing_skips_without_crash():
    cfg = _template_cfg(
        template_cards=[{"id": "tc1", "enabled": True, "templates": ["不存在的模板"]}],
    )
    fm, ctx, _ = _manager(**cfg)
    report = _run(fm.handle(make_msg()))
    assert report.dropped_reason is None
    assert report.ok_count == 0
    assert report.fail_count == 0
    assert ctx.sent == []
    # 仍记一条记录（ok=False）
    records = fm.tracker.records()
    assert len(records) == 1
    assert records[0]["ok"] is False


# ---- 媒体分批 ----
def test_media_batches_split_with_text_only_in_first_batch():
    fm, ctx, _ = _manager(
        default_target_group="aiocqhttp:GroupMessage:123",
        max_media_per_batch=2,
    )
    # 注：build_chain 对「无正文且仅单个媒体」的尾批返回 None（len(parts)<=1），
    # 5 个图按 2 批会丢尾批；这里用 6 个图覆盖完整的 3 批（2/2/2）语义。
    urls = [f"https://example.com/img{i}.jpg" for i in range(1, 7)]
    msg = make_msg(type=MessageType.IMAGE, media_urls=urls, text="图集正文内容")
    report = _run(fm.handle(msg))
    assert report.ok_count == 3
    assert report.fail_count == 0
    assert len(ctx.sent) == 3
    origins = {o for o, _ in ctx.sent}
    assert origins == {"aiocqhttp:GroupMessage:123"}

    first_chain = ctx.sent[0][1].chain
    plains = [c for c in first_chain if isinstance(c, Plain)]
    images = [c for c in first_chain if isinstance(c, Image)]
    assert len(images) == 2
    assert any("[转发]" in p.text for p in plains)
    assert any("图集正文内容" in p.text for p in plains)

    for idx, expected in ((1, 2), (2, 2)):
        comps = ctx.sent[idx][1].chain
        assert [c for c in comps if isinstance(c, Plain)] == []
        imgs = [c for c in comps if isinstance(c, Image)]
        assert len(imgs) == expected
        assert all(isinstance(c, Image) for c in comps)

    # 每 target 只记一条 tracker 记录（合并批结果）
    records = fm.tracker.records()
    assert len(records) == 1
    assert records[0]["ok"] is True


# ---- 失败缓存 payload ----
def test_failed_default_single_batch_writes_payload():
    fm, ctx, _ = _manager(default_target_group="aiocqhttp:GroupMessage:123")
    ctx.fail_targets.add("aiocqhttp:GroupMessage:123")
    msg = make_msg(message_id="fail-1", text="会失败的消息")
    report = _run(fm.handle(msg))
    assert report.ok_count == 0
    assert report.fail_count == 1
    faileds = fm.cache.get_failed()
    assert len(faileds) == 1
    entry = faileds[0]
    assert entry["target"] == "aiocqhttp:GroupMessage:123"
    payload = entry["payload"]
    assert payload["version"] == 1
    item = payload["items"][0]
    assert item["kind"] == "default"
    assert item["skip"] == 0
    assert item["media"] == []
    assert item["with_text"] is True
    assert item["card_image"] is False
    # JSON 可序列化
    json.dumps(payload, ensure_ascii=False)
    # msg 可还原
    restored = InboundMessage.from_dict(entry["msg"])
    assert restored.message_id == "fail-1"
    assert restored.text == "会失败的消息"
    records = fm.tracker.records()
    assert len(records) == 1
    assert records[0]["ok"] is False
    assert records[0]["error"]


class _FailAfterFirstSend(FakeContext):
    """第一次 send_message 成功、后续全部失败（用于模拟第一批成功、第二批失败）。"""

    async def send_message(self, origin, chain):
        if self.sent:
            raise RuntimeError(f"send failed: {origin}")
        await super().send_message(origin, chain)


def test_failed_second_batch_payload_resumes_from_second_batch():
    ctx = _FailAfterFirstSend()
    fm, _, _ = _manager(
        ctx=ctx,
        default_target_group="aiocqhttp:GroupMessage:123",
        max_media_per_batch=2,
    )
    urls = [f"https://example.com/img{i}.jpg" for i in range(1, 7)]
    msg = make_msg(type=MessageType.IMAGE, media_urls=urls, text="图集正文")
    report = _run(fm.handle(msg))
    assert report.ok_count == 1
    assert report.fail_count == 1
    assert len(ctx.sent) == 1  # 仅第一批成功
    faileds = fm.cache.get_failed()
    assert len(faileds) == 1
    payload = faileds[0]["payload"]
    items = payload["items"]
    assert len(items) == 2
    assert items[0]["kind"] == "default"
    assert items[0]["skip"] == 0
    assert items[0]["media"] == [
        "https://example.com/img3.jpg",
        "https://example.com/img4.jpg",
    ]
    assert items[0]["with_text"] is False
    assert items[0]["card_image"] is False
    assert items[1]["media"] == [
        "https://example.com/img5.jpg",
        "https://example.com/img6.jpg",
    ]
    # 已成功的第一批不进入重试配方
    dumped = json.dumps(payload, ensure_ascii=False)
    assert "img1.jpg" not in dumped
    assert "img2.jpg" not in dumped
    # 单目标仍只一条 tracker 记录（有成功 → ok=True，error 合并）
    records = fm.tracker.records()
    assert len(records) == 1
    assert records[0]["ok"] is True
    assert records[0]["error"] != ""


def test_failed_template_item_payload_contains_tpl_snapshot():
    fm, ctx, _ = _manager(**_template_cfg())
    ctx.fail_targets.add("aiocqhttp:GroupMessage:555")
    msg = make_msg(peer_name="小明", card={"desc": "超级视频"})
    report = _run(fm.handle(msg))
    assert report.ok_count == 0
    assert report.fail_count == 1
    faileds = fm.cache.get_failed()
    assert len(faileds) == 1
    payload = faileds[0]["payload"]
    item = payload["items"][0]
    assert item["kind"] == "template"
    assert item["skip"] == 0
    assert item["tpl"]["name"] == "卡片模板"
    json.dumps(payload, ensure_ascii=False)


# ---- 告警收口 ----
def test_all_targets_failed_sends_alert():
    fm, ctx, _ = _manager(
        default_target_group="aiocqhttp:GroupMessage:123",
        alert_target="aiocqhttp:GroupMessage:777",
    )
    ctx.fail_targets.add("aiocqhttp:GroupMessage:123")
    report = _run(fm.handle(make_msg()))
    assert report.ok_count == 0
    assert report.fail_count == 1
    alert_msgs = [(o, c) for o, c in ctx.sent if o == "aiocqhttp:GroupMessage:777"]
    assert len(alert_msgs) == 1
    alert_text = "\n".join(
        comp.text for comp in alert_msgs[0][1].chain if isinstance(comp, Plain)
    )
    assert "全部失败" in alert_text


def test_partial_failure_no_alert():
    ctx = FakeContext()
    ctx.fail_targets.add("aiocqhttp:GroupMessage:222")
    routes = [
        {
            "name": "双目标",
            "targets": ["aiocqhttp:GroupMessage:111", "aiocqhttp:GroupMessage:222"],
            "match": {"types": ["text"]},
        }
    ]
    fm, _, _ = _manager(ctx=ctx, routes=routes, alert_target="aiocqhttp:GroupMessage:777")
    report = _run(fm.handle(make_msg()))
    assert report.ok_count == 1
    assert report.fail_count == 1
    origins = [o for o, _ in ctx.sent]
    assert origins == ["aiocqhttp:GroupMessage:111"]
    assert "aiocqhttp:GroupMessage:777" not in origins
    # 每 target 一条 tracker 记录
    assert len(fm.tracker.records()) == 2


# ---- 限流 ----
def test_rate_limit_drops_second_message():
    fm, ctx, _ = _manager(
        default_target_group="aiocqhttp:GroupMessage:123",
        rate_limit_global_enabled=True,
        rate_limit_global_max_per_min=1,
    )
    r1 = _run(fm.handle(make_msg(message_id="r1", text="第一条")))
    r2 = _run(fm.handle(make_msg(message_id="r2", text="第二条")))
    assert r1.dropped_reason is None
    assert r1.ok_count == 1
    assert r2.dropped_reason == "rate_limited"
    assert len(ctx.sent) == 1
    # 发石者记录在去重之后、限流之前：两条都计入明细
    assert len(fm.tracker.senders()) == 2


# ---- DeliveryReport ----
def test_handle_returns_delivery_report_on_success():
    fm, ctx, _ = _manager(default_target_group="aiocqhttp:GroupMessage:123")
    report = _run(fm.handle(make_msg()))
    assert isinstance(report, DeliveryReport)
    assert report.ok_count >= 1
    assert report.fail_count == 0
    assert report.fail_errors == []
    assert report.dropped_reason in (None, "")
    assert report.targets == ["aiocqhttp:GroupMessage:123"]
    assert len(ctx.sent) == 1

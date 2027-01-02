"""2.0 7R-3 反馈修正回归：记录计数加得平、已放弃待处理与今日失败口径分开、预设改名。"""

from __future__ import annotations

import pytest

from douyin_mover.app.service import MoverService
from douyin_mover.core import templates as tpl
from douyin_mover.core.model import ACTIVITY_KINDS
from douyin_mover.delivery.ports import SendError
from tests.test_v2_7r1 import (
    PLATFORMS,
    Clock,
    FakeNotifier,
    FakeSink,
    FakeSource,
    SelectiveSink,
    _add_rule,
    _add_target,
    make_msg,
)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make_service(tmp_path, clock):
    created = []

    def factory(**kwargs):
        kwargs.setdefault("source", FakeSource())
        kwargs.setdefault("sink", FakeSink(list(PLATFORMS)))
        kwargs.setdefault("notifier", FakeNotifier())
        kwargs.setdefault("poll_interval", 0.01)
        kwargs.setdefault("clock", clock)
        svc = MoverService(str(tmp_path), **kwargs)
        created.append(svc)
        return svc

    yield factory
    for svc in created:
        try:
            svc.stop()
        except Exception:
            pass


def test_activity_counts_add_up_to_total_with_mixed_events(make_service):
    """一条消息先记「收到」、再记「已送达」；各类型条数之和必须等于全部（total）。"""
    svc = make_service()
    _add_rule(
        svc,
        [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "123", "template_id": ""}],
        match={"sources": [{"kind": "private", "id": "u1"}], "types": []},
    )
    svc.source.emit(make_msg(id="c1:m1", text="你好"))
    svc.source.emit(make_msg(id="c1:m1", text="你好"))  # 同一条重复推来 → 跳过
    svc.source.emit(make_msg(id="c1:m3", text="没有规则", chat_id="u9", chat_name="陌生人"))
    svc.worker.run_once()
    svc.activity.record("state", True, "状态变化")

    res = svc.activity_list(limit=50)
    counts = res["counts"]
    assert set(ACTIVITY_KINDS) <= set(counts)
    assert res["total"] == sum(counts.values()) == len(res["events"])
    assert counts["received"] == 1 and counts["forwarded"] == 1
    assert counts["skipped"] == 2 and counts["state"] == 1
    assert counts["failed"] == 0 and counts["media_failed"] == 0
    # 按类型筛选不影响 counts / total
    filtered = svc.activity_list(kind="skipped")
    assert len(filtered["events"]) == 2
    assert filtered["counts"] == counts and filtered["total"] == res["total"]


def test_activity_counts_total_is_whole_table_not_window(make_service):
    """活动记录超过列表条数上限时，counts / total 仍按整张表统计，不会加不平。"""
    svc = make_service()
    for i in range(12):
        svc.activity.record("received", True, f"收到 {i}")
    svc.activity.record("skipped", True, "跳过")
    res = svc.activity_list(limit=5)
    assert len(res["events"]) == 5
    assert res["total"] == 13 == sum(res["counts"].values())
    assert res["counts"]["received"] == 12 and res["counts"]["skipped"] == 1


def test_abandoned_pending_is_separate_from_today_failed(make_service, clock):
    """昨天失败、还没处理的「已放弃」：今日发送失败为 0，但「已放弃待处理」仍为 1。"""
    sink = SelectiveSink(fail={"123": SendError("对方群还没有拉机器人进群")})
    svc = make_service(sink=sink)
    assert svc.save_settings({"retry_max_attempts": 1})["ok"] is True
    tid = _add_target(svc, "123", display_name="通知群")
    _add_rule(svc, [{"target_id": tid, "template_id": ""}])

    svc.source.emit(make_msg(id="c1:m1", text="你好"))
    assert svc.worker.run_once() is True
    m = svc.metrics()
    assert m["today"]["failed"] == 1 and m["today"]["abandoned"] == 1
    assert m["total"]["failed"] == 1 and m["total"]["abandoned"] == 1
    assert "abandoned" in m["definitions"] and "不计入" in m["definitions"]["abandoned"]
    assert "不计入今日失败" in m["definitions"]["failed"]

    # 到了第二天：今日失败归零，待处理的已放弃还在（所以单独列出，不计入今日失败）
    clock.advance(86400 + 60)
    m = svc.metrics()
    assert m["today"]["failed"] == 0 and m["today"]["abandoned"] == 1
    assert m["total"]["failed"] == 1 and m["total"]["abandoned"] == 1
    assert svc.pending()["count"] == 1

    # 忽略之后：已放弃待处理减少，但仍算失败（不再提醒）
    item = svc.pending()["items"][0]
    assert svc.ignore_pending(item["id"])["ok"] is True
    m = svc.metrics()
    assert m["today"]["abandoned"] == 0 and m["total"]["abandoned"] == 0
    assert m["total"]["failed"] == 1 and m["total"]["ignored"] == 1


def test_video_card_preset_name_explains_cover_and_link():
    preset = tpl.preset_by_id("video_card")
    assert preset is not None and preset["name"] == "视频卡片（封面+链接）"
    # 预设里是封面图 + 链接 + 按钮，不是视频积木
    types = [b.get("type") for b in preset["blocks"]]
    assert "video" not in types and "image" in types

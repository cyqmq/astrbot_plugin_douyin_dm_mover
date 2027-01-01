"""2.0 第 0 步验收：契约与骨架（模型、默认值、端口、测试替身）。"""

from __future__ import annotations

import json

import pytest

import douyin_mover
from douyin_mover.app.ports import Notifier
from douyin_mover.core import defaults
from douyin_mover.core.model import (
    IncomingMessage,
    Match,
    Media,
    RecoveryReport,
    RenderedMessage,
    Route,
    Source,
    SourceRef,
    SourceStatus,
    TargetRef,
    Template,
    new_id,
)
from douyin_mover.delivery.ports import QqSink, SendError
from douyin_mover.douyin.ports import DouyinSource, SourceListener
from tests.v2_fakes import FakeNotifier, FakeSink, FakeSource


def test_package_version():
    assert douyin_mover.__version__.startswith("2.")


def test_source_defaults_sender_to_chat():
    src = Source(kind="private", chat_id="u1", chat_name="阿明")
    assert src.sender_id == "u1"
    assert src.sender_name == "阿明"
    grp = Source(kind="group", chat_id="g1", chat_name="福利群", sender_id="u2", sender_name="小鹿")
    assert grp.sender_id == "u2"


def test_incoming_message_defaults():
    msg = IncomingMessage(id="c1:m1", source=Source(kind="private", chat_id="u1"), kind="text", text="你好")
    assert msg.recovered is False
    assert msg.media == []
    assert msg.ts > 0


def test_route_round_trip():
    route = Route(
        id="r1",
        name="视频卡片 → 福利群",
        match=Match(sources=[SourceRef(kind="private", id="u1")], types=["video_card"]),
        targets=[
            TargetRef(adapter_id="aiocqhttp", kind="group", target_id="123", templates=["t1", "t2"]),
            TargetRef(adapter_id="qq_official", kind="private", target_id="456"),
        ],
    )
    raw = json.dumps(route.to_dict(), ensure_ascii=False)
    back = Route.from_dict(json.loads(raw))
    assert back == route
    assert back.fallback is False
    assert back.enabled is True


def test_route_from_dict_tolerates_bad_data():
    route = Route.from_dict(
        {
            "id": "r9",
            "name": "坏数据",
            "match": {"sources": [{"kind": "nope", "id": "x"}, {"kind": "group", "id": "g1"}], "types": ["text", "bogus"]},
            "targets": [{"adapter_id": "", "kind": "group", "target_id": "1"}, {"adapter_id": "a", "kind": "group", "target_id": "2"}],
        }
    )
    assert [s.id for s in route.match.sources] == ["g1"]
    assert route.match.types == ["text"]
    assert len(route.targets) == 1
    assert route.targets[0].target_id == "2"


def test_route_from_dict_generates_id_when_missing():
    route = Route.from_dict({"name": "无 id"})
    assert route.id.startswith("route_")


def test_template_round_trip():
    tpl = defaults.default_template()
    raw = json.dumps(tpl.to_dict(), ensure_ascii=False)
    back = Template.from_dict(json.loads(raw))
    assert back == tpl


def test_template_from_dict_normalizes_mode():
    assert Template.from_dict({"id": "t", "name": "n", "mode": "weird"}).mode == "auto"
    assert Template.from_dict({"id": "t", "name": "n", "mode": "media"}).mode == "media"


def test_default_template_structure():
    tpl = defaults.default_template()
    assert tpl.id == defaults.DEFAULT_TEMPLATE_ID
    blocks = tpl.blocks
    ids = [b["id"] for b in blocks]
    assert len(ids) == len(set(ids))
    ys = [b["y"] for b in blocks]
    assert ys == sorted(ys)
    # 按钮只能在最后；没有视频积木；按钮不超过 5 个
    kinds = [b["kind"] for b in blocks]
    btn_idx = [i for i, k in enumerate(kinds) if k in ("button", "link")]
    assert btn_idx == list(range(len(blocks) - len(btn_idx), len(blocks)))
    assert len(btn_idx) <= 5
    assert not any(k in ("video", "video_url") for k in kinds)
    # type 与 kind 对应
    expect = {"text": "text", "image": "image", "link": "button"}
    for b in blocks:
        assert b["type"] == expect[b["kind"]]


def test_default_settings_are_complete_and_independent():
    s1 = defaults.default_settings()
    s2 = defaults.default_settings()
    assert set(s1) == set(defaults.DEFAULT_SETTINGS)
    s1["retry_backoff_seconds"].append(999)
    assert 999 not in s2["retry_backoff_seconds"]
    json.dumps(s1)


def test_rendered_message_serializable():
    msg = RenderedMessage(text="hi", media=[Media(type="image", url="https://x/1.png")])
    data = msg.to_dict()
    assert data["text"] == "hi"
    assert data["media"][0]["url"] == "https://x/1.png"
    json.dumps(data)


def test_new_id_unique_with_prefix():
    a, b = new_id("route"), new_id("route")
    assert a != b
    assert a.startswith("route_")


def test_recovery_report_summary():
    first = RecoveryReport(reason="first_connect", conversations=3)
    assert "首次连接" in first.summary()
    gap = RecoveryReport(reason="disconnect", gap_seconds=130, conversations=1, recovered=3)
    text = gap.summary()
    assert "连接断开后重连" in text
    assert "2 分 10 秒" in text
    assert "3 条" in text
    assert "不转发" in text
    empty = RecoveryReport(reason="heartbeat_timeout", gap_seconds=5, conversations=2)
    assert "没有漏消息" in empty.summary()
    assert "连接僵死" in empty.summary()
    assert RecoveryReport(reason="bogus").reason_text() == "未知原因"


def test_fakes_implement_ports():
    src = FakeSource()
    sink = FakeSink()
    notifier = FakeNotifier()
    assert isinstance(src, DouyinSource)
    assert isinstance(sink, QqSink)
    assert isinstance(notifier, Notifier)


class _Collector:
    def __init__(self):
        self.messages = []
        self.statuses = []
        self.reports = []

    def on_message(self, msg):
        self.messages.append(msg)

    def on_status(self, status):
        self.statuses.append(status)

    def on_recovered(self, report):
        self.reports.append(report)


def test_fake_source_emits_to_listener():
    col = _Collector()
    assert isinstance(col, SourceListener)
    src = FakeSource(col)
    src.emit(IncomingMessage(id="c1:m1", source=Source(kind="private", chat_id="u1")))
    src.set_status(SourceStatus(state="online", nickname="小号"))
    src.emit_recovery(RecoveryReport(reason="disconnect"))
    assert len(col.messages) == 1
    assert col.statuses[-1].state == "online"
    assert col.reports[-1].reason == "disconnect"
    assert src.status().state == "online"
    assert src.request_qr().state == "pending"
    assert src.submit_mfa("123456") is True
    assert src.mfa_codes == ["123456"]


def test_fake_sink_records_and_fails():
    sink = FakeSink()
    target = TargetRef(adapter_id="aiocqhttp", kind="group", target_id="1")
    sink.send(target, RenderedMessage(text="a"))
    sink.fail_times = 1
    with pytest.raises(SendError):
        sink.send(target, RenderedMessage(text="b"))
    sink.send(target, RenderedMessage(text="c"))
    assert [m.text for _, m in sink.sent] == ["a", "c"]
    assert sink.platforms()[0].id == "aiocqhttp"

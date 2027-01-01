"""2.0 7R-2 反馈修正回归：重试次数与间隔一一对应、长文字不截断、测试告警、指标口径、目标叫法。"""

from __future__ import annotations

import pytest

from douyin_mover.app.service import MoverService
from douyin_mover.core import defaults
from douyin_mover.core import templates as tpl
from douyin_mover.core import validate
from douyin_mover.delivery.ports import PlatformInfo
from douyin_mover.delivery.sender import AstrBotQqSink
from tests.helpers import FakeContext
from tests.test_v2_7r1 import PLATFORMS, Clock, FakeNotifier, FakeSink, FakeSource, make_msg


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


# ---------------------------------------------------------------------------
# 重试模型：最多尝试 N 次（含首次），间隔个数 = N - 1
# ---------------------------------------------------------------------------
def test_retry_defaults_match_intervals():
    settings = defaults.default_settings()
    assert settings["retry_max_attempts"] == 4
    assert settings["retry_backoff_seconds"] == [5, 30, 120]
    assert validate.validate_settings(settings) == []


def test_normalize_settings_aligns_intervals():
    norm = defaults.normalize_settings({"retry_max_attempts": 1, "retry_backoff_seconds": [5, 30]})
    assert norm["retry_backoff_seconds"] == []
    norm = defaults.normalize_settings({"retry_max_attempts": 3, "retry_backoff_seconds": [5, 30, 120]})
    assert norm["retry_backoff_seconds"] == [5, 30]
    norm = defaults.normalize_settings({"retry_max_attempts": 4, "retry_backoff_seconds": [7]})
    assert norm["retry_backoff_seconds"] == [7, 7, 7]
    norm = defaults.normalize_settings({"retry_max_attempts": 2, "retry_backoff_seconds": []})
    assert norm["retry_backoff_seconds"] == [5]


def test_save_settings_checks_and_normalizes_retry_pair(make_service):
    svc = make_service()
    bad = svc.save_settings({"retry_max_attempts": 4, "retry_backoff_seconds": [5, 30]})
    assert bad["ok"] is False
    assert bad["issues"] == ["重试间隔的个数要和尝试次数对应：最多尝试 4 次（含首次）需要 3 个间隔，现在有 2 个"]
    assert svc.settings()["settings"]["retry_backoff_seconds"] == [5, 30, 120]

    # 只改间隔：也按当前次数检查个数
    bad2 = svc.save_settings({"retry_backoff_seconds": [1, 2]})
    assert bad2["ok"] is False and "需要 3 个间隔" in bad2["issues"][0]

    ok = svc.save_settings({"retry_max_attempts": 2})
    assert ok["ok"] is True
    saved = svc.settings()["settings"]
    assert saved["retry_max_attempts"] == 2
    assert saved["retry_backoff_seconds"] == [5]

    ok = svc.save_settings({"retry_max_attempts": 1, "retry_backoff_seconds": []})
    assert ok["ok"] is True
    assert svc.settings()["settings"]["retry_backoff_seconds"] == []


def test_config_load_normalizes_old_settings(tmp_path):
    from douyin_mover.app.config import ConfigStore

    store = ConfigStore(str(tmp_path))
    store.save_settings(defaults.default_settings())
    raw = store.settings_path.read_text(encoding="utf-8")
    raw = raw.replace('"retry_max_attempts": 4', '"retry_max_attempts": 3')
    store.settings_path.write_text(raw, encoding="utf-8")
    loaded = store.load_settings()
    assert loaded["retry_max_attempts"] == 3
    assert loaded["retry_backoff_seconds"] == [5, 30]


# ---------------------------------------------------------------------------
# 长文字：不截断，按行拆成多条 QQ 消息
# ---------------------------------------------------------------------------
def test_long_text_kept_and_split_by_limit():
    long_text = "第一行" * 30
    rendered = tpl.render_template({"blocks": [{"id": "t", "type": "text", "text": "${body}"}]}, make_msg(text=long_text), max_length=20)
    assert rendered is not None
    assert rendered.text == long_text
    chunks = AstrBotQqSink(FakeContext(), max_text_per_message=20).build_chains(rendered)
    assert len(chunks) >= 2
    parts = [getattr(c, "chain", c) for c in chunks]
    assert "".join(p.text for c in parts for p in c if hasattr(p, "text")) == long_text


def test_service_caps_max_length_at_safety_line(make_service):
    svc = make_service()
    res = svc.save_settings({"max_message_length": 3501})
    assert res["ok"] is False and "1–3500" in res["issues"][0]
    assert svc.save_settings({"max_message_length": 3500})["ok"] is True
    assert svc._max_length() == 3500


# ---------------------------------------------------------------------------
# 测试告警
# ---------------------------------------------------------------------------
def test_alert_test_sends_to_configured_session(tmp_path, clock):
    ctx = FakeContext()
    svc = MoverService(str(tmp_path), context=ctx, source=FakeSource(), poll_interval=0.01, clock=clock)
    try:
        res = svc.test_alert()
        assert res["ok"] is False and "还没有选告警通知会话" in res["detail"]
        assert svc.save_settings({"alert_target": "aiocqhttp:GroupMessage:999"})["ok"] is True
        res = svc.test_alert()
        assert res["ok"] is True
        assert "测试告警已发到" in res["detail"]
        umo, chain = ctx.sent[-1]
        assert umo == "aiocqhttp:GroupMessage:999"
        assert "测试告警" in chain.chain[0].text
    finally:
        svc.stop()


def test_alert_test_reports_failure(tmp_path, clock):
    class BoomNotifier(FakeNotifier):
        def target(self):
            return "aiocqhttp:GroupMessage:999"

        def notify(self, text):
            return False

    svc = MoverService(str(tmp_path), source=FakeSource(), notifier=BoomNotifier(), poll_interval=0.01, clock=clock)
    try:
        res = svc.test_alert()
        assert res["ok"] is False and "测试告警没有发出去" in res["detail"]
    finally:
        svc.stop()


# ---------------------------------------------------------------------------
# 指标口径 / 目标叫法
# ---------------------------------------------------------------------------
def test_metrics_include_matched(make_service):
    svc = make_service()
    svc.save_rules([{"id": "r1", "name": "规则一", "enabled": True, "match": {"sources": [], "types": []}, "targets": [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "123", "template_id": ""}]}])
    svc.source.emit(make_msg(id="c1:m1", text="你好"))
    svc.source.emit(make_msg(id="c1:m2", text="重复"))
    svc.source.emit(make_msg(id="c1:m2", text="重复"))
    metrics = svc.metrics()
    today = metrics["today"]
    assert today["received"] == 3  # 重复推来的那条也算「收到」，但记在「已跳过」里
    assert today["skipped_duplicate"] == 1
    assert today["skipped"] == 1
    assert today["matched"] == 2  # 收到 − 已跳过
    assert "收到 = 已跳过 + 已送达 + 部分成功 + 发送失败 + 媒体下载失败" in metrics["definitions"]["received"]
    assert "此刻数量" in metrics["definitions"]["retrying"]
    assert today["media_failed"] == 0 and "media_failed" in metrics["definitions"]


def _fail_one_job(svc):
    svc.save_settings({"retry_max_attempts": 1})
    tid = svc.save_target({"adapter": "aiocqhttp", "kind": "group", "value": "123", "display_name": "测试群"})["target"]["id"]
    svc.save_rules(
        [{"id": "r1", "name": "规则一", "enabled": True, "match": {"sources": [], "types": []}, "targets": [{"target_id": tid, "template_id": ""}]}]
    )
    svc.sink.fail_times = 50
    svc.source.emit(make_msg(id="c1:m1", text="你好"))
    svc.worker.run_once()
    return svc.queue.failed_jobs()[0]


def test_restore_ignored_job_and_issue(make_service):
    svc = make_service()
    job = _fail_one_job(svc)
    res = svc.ignore_pending(f"job:{job.id}")
    assert res["ok"] is True and res["changed"] is True
    assert all(it["id"] != f"job:{job.id}" for it in svc.pending()["items"])

    back = svc.restore_pending(f"job:{job.id}")
    assert back["ok"] is True and back["changed"] is True
    items = svc.pending()["items"]
    assert any(it["id"] == f"job:{job.id}" for it in items)
    assert svc.restore_pending(f"job:{job.id}")["changed"] is False

    issue = svc.pending_store.add("media_download_failed", "图片下载失败：链接已过期", {"url": "https://x"})
    assert svc.ignore_pending(issue.id)["changed"] is True
    assert svc.restore_pending(issue.id)["changed"] is True
    assert svc.pending_store.get(issue.id).status == "open"


def test_media_issue_can_retry_when_job_known(make_service):
    svc = make_service()
    job = _fail_one_job(svc)
    plain = svc.pending_store.add("media_download_failed", "没有对应任务：链接已过期", {"url": "https://x"})
    item = [it for it in svc.pending()["items"] if it["id"] == plain.id][0]
    assert item["actions"] == ["ignore"] and item["retryable"] is False
    assert svc.retry_pending(plain.id)["ok"] is False

    linked = svc.pending_store.add(
        "media_download_failed", "有对应任务：链接已过期", {"url": "https://x", "job_id": job.id}
    )
    item = [it for it in svc.pending()["items"] if it["id"] == linked.id][0]
    assert item["actions"] == ["retry", "ignore"] and item["retryable"] is True
    res = svc.retry_pending(linked.id)
    assert res["ok"] is True and "重新拉取媒体" in res["detail"]
    assert svc.pending_store.get(linked.id).status == "resolved"
    assert svc.queue.get(job.id).status == "pending"


def test_media_failed_activity_and_metric(make_service):
    svc = make_service()
    target = svc.save_target({"adapter": "aiocqhttp", "kind": "group", "value": "987654", "display_name": "福利群"})["target"]
    svc.save_rules(
        [
            {
                "id": "r1",
                "name": "规则一",
                "enabled": True,
                "match": {"sources": [], "types": []},
                "targets": [{"target_id": target["id"], "template_id": ""}],
            }
        ]
    )
    issue = svc.pending_store.add(
        "media_download_failed",
        "阿明 的图片消息里有一张图片下载失败：链接已过期",
        {
            "message_id": "c1:m10",
            "target": "aiocqhttp:group:987654",
            "url": "https://x/a.jpg",
            "media_index": 1,
            "error": "链接已过期",
            "source": {"kind": "private", "chat_id": "1001", "chat_name": "阿明"},
        },
    )
    events = svc.activity_list(kind="media_failed")["events"]
    assert len(events) == 1
    event = events[0]
    assert event["kind_text"] == "媒体下载失败" and "媒体下载失败（福利群）" in event["summary"]
    detail = event["detail"]
    assert detail["issue_id"] == issue.id and detail["message_id"] == "c1:m10"
    assert detail["media_index"] == 1 and detail["error"] == "链接已过期" and detail["url"] == "https://x/a.jpg"
    assert detail["source"]["chat_name"] == "阿明"
    assert svc.activity_list()["counts"]["media_failed"] == 1
    assert svc.metrics()["total"]["media_failed"] == 1
    # 重复上报（同类型 + 同摘要）只更新已有问题，不重复写活动、不重复计数
    svc.pending_store.add(
        "media_download_failed", "阿明 的图片消息里有一张图片下载失败：链接已过期", {"url": "https://x/b.jpg"}
    )
    assert len(svc.activity_list(kind="media_failed")["events"]) == 1
    assert svc.metrics()["total"]["media_failed"] == 1


def test_retry_all_includes_media_issue(make_service):
    svc = make_service()
    job = _fail_one_job(svc)
    issue = svc.pending_store.add(
        "media_download_failed",
        "图片下载失败：链接已过期",
        {"message_id": job.message_id, "target": "aiocqhttp:group:123", "url": "https://x", "job_id": job.id},
    )
    res = svc.retry_all_pending()
    assert res["ok"] is True and res["retried"] == 1 and res["media_retried"] == 1
    assert "重新拉取媒体" in res["detail"]
    assert svc.queue.get(job.id).status == "pending"
    assert svc.pending_store.get(issue.id).status == "resolved"


def test_save_rules_puts_fallback_last(make_service):
    svc = make_service()
    target = svc.save_target({"adapter": "aiocqhttp", "kind": "group", "value": "123"})["target"]
    rules = [
        {
            "id": "fb",
            "name": "兜底",
            "enabled": True,
            "fallback": True,
            "match": {"sources": [], "types": []},
            "targets": [{"target_id": target["id"], "template_id": ""}],
        },
        {
            "id": "r1",
            "name": "普通",
            "enabled": True,
            "fallback": False,
            "match": {"sources": [], "types": ["text"]},
            "targets": [{"target_id": target["id"], "template_id": ""}],
        },
    ]
    res = svc.save_rules(rules)
    assert res["ok"] is True
    assert [r["id"] for r in svc.rules()["rules"]] == ["r1", "fb"]


def test_activity_list_includes_counts(make_service):
    svc = make_service()
    svc.activity.record("received", True, "收到一条")
    svc.activity.record("received", True, "又收到一条")
    svc.activity.record("skipped", True, "跳过一条")
    res = svc.activity_list(kind="received")
    assert len(res["events"]) == 2
    assert res["counts"]["received"] == 2
    assert res["counts"]["skipped"] == 1


def test_pipeline_summaries_use_target_display_name(make_service):
    svc = make_service()
    saved = svc.save_target({"adapter": "aiocqhttp", "kind": "group", "value": "987654", "display_name": "福利群"})
    tid = saved["target"]["id"]
    svc.save_rules(
        [
            {
                "id": "r1",
                "name": "规则一",
                "enabled": True,
                "match": {"sources": [], "types": []},
                "targets": [{"target_id": tid, "template_id": ""}],
            }
        ]
    )
    svc.source.emit(make_msg(id="c1:m1", text="你好"))
    svc.worker.run_once()
    events = svc.activity_list(limit=10)["events"]
    forwarded = [e for e in events if e["kind"] == "forwarded"]
    assert forwarded and forwarded[0]["summary"] == "消息已发到 福利群"
    assert forwarded[0]["kind_text"] == "已送达"
    assert forwarded[0]["detail"]["target"] == "aiocqhttp:group:987654"

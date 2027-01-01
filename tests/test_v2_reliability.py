"""2.0 第 5 步验收：可靠性与可观测（去重窗口、失败重试、限速、死信告警、活动记录、补拉记录）。"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from datetime import datetime

import pytest

from douyin_mover.app.activity import ActivityLog, event_to_dict, kind_text, recovery_detail
from douyin_mover.app.dedupe import DedupeWindow
from douyin_mover.app.notify import (
    AstrBotNotifier,
    dead_letter_text,
    needs_login_text,
    target_text,
)
from douyin_mover.app.pipeline import Pipeline
from douyin_mover.core import defaults, policy
from douyin_mover.core.model import (
    ActivityEvent,
    DeliveryJob,
    IncomingMessage,
    Match,
    RecoveryReport,
    RenderedMessage,
    Route,
    Source,
    SourceStatus,
    TargetRef,
)
from douyin_mover.delivery.ports import QqSink, SendError
from douyin_mover.delivery.queue import DeliveryQueue
from douyin_mover.delivery.worker import DeliveryWorker
from douyin_mover.douyin.ports import SourceListener
from douyin_mover.store import SCHEMA_VERSION, Store
from tests.v2_fakes import FakeNotifier, FakeSink, FakeSource

GROUP = TargetRef(adapter_id="aiocqhttp", kind="group", target_id="123")
GROUP2 = TargetRef(adapter_id="aiocqhttp", kind="group", target_id="456")
PRIVATE = TargetRef(adapter_id="aiocqhttp", kind="private", target_id="789")
KEY_A = policy.target_key(GROUP)
KEY_B = policy.target_key(GROUP2)


def make_msg(
    *,
    id="c1:m1",
    kind="text",
    chat_kind="private",
    chat_id="u1",
    chat_name="阿明",
    sender_id="",
    sender_name="",
    text="你好",
    title="",
    link="",
    media=None,
    recovered=False,
):
    return IncomingMessage(
        id=id,
        source=Source(kind=chat_kind, chat_id=chat_id, chat_name=chat_name, sender_id=sender_id, sender_name=sender_name),
        kind=kind,
        text=text,
        title=title,
        link=link,
        media=list(media or []),
        ts=datetime(2027, 1, 1, 14, 32).timestamp(),
        recovered=recovered,
    )


def make_route(rid="r1", name="规则", match=None, targets=None, enabled=True, fallback=False):
    return Route(
        id=rid,
        name=name,
        enabled=enabled,
        fallback=fallback,
        match=match or Match(),
        targets=targets if targets is not None else [GROUP],
    )


def make_job(attempts=1, target=None, message_id="c1:m1"):
    return DeliveryJob(
        id="job_x",
        message_id=message_id,
        route_id="r1",
        target=target or GROUP,
        payload=[RenderedMessage(text="hi")],
        status="sending",
        attempts=attempts,
    )


class Clock:
    """可控时钟：now[0] 是当前时间。"""

    def __init__(self, start=1000.0):
        self.now = [float(start)]

    def __call__(self):
        return self.now[0]

    def advance(self, seconds):
        self.now[0] += float(seconds)
        return self.now[0]


class SinkCtx:
    """模拟 AstrBot Context（供告警发送用）。"""

    def __init__(self):
        self.sent = []
        self.result = True
        self.error = None

    async def send_message(self, umo, chain):
        if self.error is not None:
            raise self.error
        self.sent.append((umo, chain))
        return self.result


class RaisingSink:
    def __init__(self, exc):
        self.exc = exc
        self.calls = 0

    def send(self, target, message):
        self.calls += 1
        raise self.exc

    def platforms(self):
        return []


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "state.db")
    yield s
    s.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def queue(store, clock):
    return DeliveryQueue(store, clock=clock)


# ============================================================
# 1. 存储升级
# ============================================================


class TestSchemaUpgrade:
    def test_fresh_store_has_v2_tables(self, store):
        assert store.get_kv("schema_version") == str(SCHEMA_VERSION)
        names = {r["name"] for r in store.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"kv", "jobs", "sent_keys", "activity"} <= names

    def test_v1_database_upgrades_without_losing_jobs(self, tmp_path):
        path = tmp_path / "old.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE jobs (
                id TEXT PRIMARY KEY, message_id TEXT NOT NULL, route_id TEXT NOT NULL,
                target_key TEXT NOT NULL, target_json TEXT NOT NULL, payload_json TEXT NOT NULL,
                status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                next_at REAL NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL, updated_at REAL NOT NULL
            );
            INSERT INTO kv (key, value) VALUES ('schema_version', '1');
            INSERT INTO jobs VALUES ('job_old', 'c1:m1', 'r1', 'aiocqhttp:group:123',
                '{"adapter_id":"aiocqhttp","kind":"group","target_id":"123"}',
                '[{"text":"hi","media":[]}]', 'pending', 0, 0, '', 1000, 1000);
            """
        )
        conn.commit()
        conn.close()

        s = Store(path)
        assert s.get_kv("schema_version") == str(SCHEMA_VERSION)
        names = {r["name"] for r in s.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"sent_keys", "activity"} <= names
        jobs = DeliveryQueue(s).list()
        assert [j.id for j in jobs] == ["job_old"]
        s.close()


# ============================================================
# 2. 去重窗口
# ============================================================


class TestDedupeWindow:
    def test_first_seen_then_duplicate_within_window(self, store, clock):
        d = DedupeWindow(store, 60, clock=clock)
        assert d.check_and_remember("c1:m1", 1000.0) is True
        assert d.check_and_remember("c1:m1", 1000.0) is False
        assert d.check_and_remember("c1:m1", 1059.0) is False
        assert d.seen("c1:m1", 1059.0) is True
        # 窗口过了（60 秒），再次出现算新消息并刷新时间
        assert d.check_and_remember("c1:m1", 1060.0) is True
        assert d.seen("c1:m1", 1119.0) is True
        assert d.seen("c1:m1", 1120.0) is False
        # 不同的键互不影响
        assert d.check_and_remember("c1:m2", 1000.0) is True

    def test_window_zero_disables_dedupe(self, store):
        d = DedupeWindow(store, 0)
        assert d.check_and_remember("c1:m1", 1000.0) is True
        assert d.check_and_remember("c1:m1", 1000.0) is True
        assert d.seen("c1:m1", 1000.0) is False
        assert d.prune(1000.0) == 0
        assert store.query("SELECT * FROM sent_keys") == []

    def test_empty_key_is_ignored(self, store):
        d = DedupeWindow(store, 60)
        assert d.check_and_remember("", 1000.0) is True
        assert d.check_and_remember("", 1000.0) is True
        assert store.query("SELECT * FROM sent_keys") == []

    def test_prune_removes_expired_keys(self, store):
        d = DedupeWindow(store, 60, clock=Clock())
        d.check_and_remember("old", 1000.0)
        d.check_and_remember("fresh", 1100.0)
        assert d.prune(1110.0) == 1
        assert d.seen("old", 1110.0) is False
        assert d.seen("fresh", 1110.0) is True
        assert d.check_and_remember("old", 1110.0) is True

    def test_persists_across_restart(self, tmp_path):
        s1 = Store(tmp_path / "state.db")
        assert DedupeWindow(s1, 60).check_and_remember("c1:m1", 1000.0) is True
        s1.close()

        s2 = Store(tmp_path / "state.db")
        d2 = DedupeWindow(s2, 60)
        assert d2.check_and_remember("c1:m1", 1001.0) is False
        assert d2.check_and_remember("c1:m1", 2000.0) is True
        s2.close()

    def test_window_can_be_hot_swapped(self, store):
        window = [0]
        d = DedupeWindow(store, lambda: window[0], clock=Clock())
        assert d.check_and_remember("k", 1000.0) is True
        assert d.check_and_remember("k", 1000.0) is True  # 0 = 不去重
        window[0] = 30
        assert d.check_and_remember("k", 1000.0) is True  # 表里还没有
        assert d.check_and_remember("k", 1000.0) is False
        assert d.window() == 30.0


# ============================================================
# 3. 队列：重试 / 死信 / 限流感知取任务
# ============================================================


class TestQueueRetryAndAllow:
    def test_mark_retry_schedules_next_attempt(self, queue, clock):
        job = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        first = queue.claim_next(1000.0)
        assert first.attempts == 1
        retried = queue.mark_retry(job.id, "网络抖动", next_at=1005.0, now=1000.0)
        assert retried.status == "pending"
        assert retried.last_error == "网络抖动"
        assert retried.attempts == 1
        assert retried.next_at == 1005.0
        assert queue.counts() == {"pending": 1, "sending": 0, "failed": 0}
        assert queue.claim_next(1004.9) is None
        again = queue.claim_next(1005.0)
        assert again.id == job.id
        assert again.attempts == 2
        # 同一条消息 × 同一个目标不会因为重试被再次入队
        assert queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")]) is None

    def test_claim_next_skips_rate_limited_targets_but_keeps_order(self, queue):
        a1 = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="A1")])
        a2 = queue.enqueue("c1:m2", "r1", GROUP, [RenderedMessage(text="A2")])
        b1 = queue.enqueue("c1:m3", "r1", GROUP2, [RenderedMessage(text="B1")])
        claimed = queue.claim_next(2000.0, allow=lambda key: key != KEY_A)
        assert claimed.id == b1.id
        assert queue.claim_next(2000.0, allow=lambda key: key != KEY_A) is None
        # 放开后同一目标仍按入队顺序
        assert queue.claim_next(2000.0).id == a1.id
        assert queue.claim_next(2000.0).id == a2.id
        assert queue.claim_next(2000.0) is None

    def test_next_due(self, queue, clock):
        assert queue.next_due() is None
        job = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        assert queue.next_due(999.0) == pytest.approx(1.0)
        assert queue.next_due(1000.0) == 0.0
        queue.claim_next(1000.0)
        assert queue.next_due(1000.0) is None
        queue.mark_retry(job.id, "x", next_at=1010.0, now=1000.0)
        assert queue.next_due(1000.0) == pytest.approx(10.0)
        assert queue.next_due(1020.0) == 0.0


# ============================================================
# 4. 投递线程：重试、死信
# ============================================================


class TestWorkerRetry:
    def _worker(self, queue, sink, clock, results=None, settings=None):
        results = results if results is not None else []
        return DeliveryWorker(
            queue,
            sink,
            settings=settings
            if settings is not None
            else {"retry_max_attempts": 3, "retry_backoff_seconds": [5, 30, 120]},
            clock=clock,
            on_result=lambda job, ok, err: results.append((job.message_id, ok, err, job.attempts)),
        ), results

    def test_failure_then_retry_succeeds(self, queue, clock):
        sink = FakeSink()
        sink.fail_times = 1
        worker, results = self._worker(queue, sink, clock)
        job = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])

        assert worker.run_once() is True
        waiting = queue.get(job.id)
        assert waiting.status == "pending"
        assert waiting.attempts == 1
        assert waiting.next_at == pytest.approx(1005.0)
        assert waiting.last_error == "模拟发送失败"
        assert results == []
        assert worker.snapshot()["retries"] == 1
        assert worker.snapshot()["failed"] == 0

        # 还没到重试时间：不发
        assert worker.run_once() is False
        assert sink.sent == []

        clock.advance(5)
        assert worker.run_once() is True
        assert [m.text for _, m in sink.sent] == ["a"]
        assert results == [("c1:m1", True, "", 2)]
        assert queue.counts() == {"pending": 0, "sending": 0, "failed": 0}
        assert worker.snapshot()["sent"] == 1
        assert worker.snapshot()["retries"] == 1

    def test_retries_exhausted_goes_dead_and_notifies_once(self, queue, clock):
        sink = FakeSink()
        sink.fail_times = 99
        worker, results = self._worker(queue, sink, clock)
        job = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])

        assert worker.run_once() is True  # 第 1 次失败 → 5 秒后
        assert queue.get(job.id).next_at == pytest.approx(1005.0)
        clock.advance(5)
        assert worker.run_once() is True  # 第 2 次失败 → 30 秒后
        assert queue.get(job.id).next_at == pytest.approx(1035.0)
        clock.advance(30)
        assert worker.run_once() is True  # 第 3 次失败 → 死信
        dead = queue.get(job.id)
        assert dead.status == "failed"
        assert dead.attempts == 3
        assert dead.last_error == "模拟发送失败"
        assert results == [("c1:m1", False, "模拟发送失败", 3)]
        assert worker.snapshot()["failed"] == 1
        assert worker.snapshot()["retries"] == 2
        # 死信不再重发
        clock.advance(1000)
        assert worker.run_once() is False
        assert sink.sent == []

    def test_backoff_uses_last_value_when_list_shorter(self, queue, clock):
        sink = FakeSink()
        sink.fail_times = 99
        worker, _ = self._worker(
            queue, sink, clock, settings={"retry_max_attempts": 3, "retry_backoff_seconds": [7]}
        )
        job = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        worker.run_once()
        assert queue.get(job.id).next_at == pytest.approx(1007.0)
        clock.advance(7)
        worker.run_once()
        assert queue.get(job.id).next_at == pytest.approx(1014.0)

    def test_non_retryable_error_goes_dead_immediately(self, queue, clock):
        sink = RaisingSink(SendError("找不到 QQ 平台「aiocqhttp」", retryable=False))
        worker, results = self._worker(queue, sink, clock)
        job = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        assert worker.run_once() is True
        dead = queue.get(job.id)
        assert dead.status == "failed"
        assert dead.attempts == 1
        assert dead.last_error == "找不到 QQ 平台「aiocqhttp」"
        assert sink.calls == 1
        assert results == [("c1:m1", False, "找不到 QQ 平台「aiocqhttp」", 1)]
        assert worker.snapshot()["retries"] == 0

    def test_unexpected_error_is_retryable(self, queue, clock):
        sink = RaisingSink(RuntimeError("连接被重置"))
        worker, results = self._worker(queue, sink, clock)
        job = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        worker.run_once()
        assert queue.get(job.id).status == "pending"
        assert queue.get(job.id).last_error == "连接被重置"
        assert results == []

    def test_settings_callable_hot_swap(self, queue, clock):
        sink = FakeSink()
        sink.fail_times = 99
        settings = {"retry_max_attempts": 2, "retry_backoff_seconds": [5]}
        worker, results = self._worker(queue, sink, clock, settings=lambda: settings)
        job = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        settings["retry_max_attempts"] = 1
        worker.run_once()
        assert queue.get(job.id).status == "failed"
        assert len(results) == 1

    def test_retry_keeps_other_targets_moving(self, queue, clock):
        sink = FakeSink()
        sink.fail_times = 1
        worker, _ = self._worker(queue, sink, clock)
        first = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="A1")])
        queue.enqueue("c1:m2", "r1", GROUP2, [RenderedMessage(text="B1")])
        assert worker.run_once() is True  # A1 失败 → 5 秒后重试
        assert queue.get(first.id).status == "pending"
        # B1 不受 A1 重试影响，马上发
        assert worker.run_once() is True
        assert [m.text.splitlines()[-1] for _, m in sink.sent] == ["B1"]
        clock.advance(5)
        assert worker.run_once() is True
        assert [m.text.splitlines()[-1] for _, m in sink.sent] == ["B1", "A1"]


# ============================================================
# 5. 投递线程：限速
# ============================================================


class TestWorkerRateLimit:
    def test_per_target_limit_skips_limited_target(self, queue, clock):
        sink = FakeSink()
        limiter = policy.RateLimiter(global_per_min=0, per_target_per_min=1)
        worker = DeliveryWorker(
            queue,
            sink,
            limiter=limiter,
            settings={"retry_max_attempts": 1},
            clock=clock,
        )
        a1 = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="A1")])
        queue.enqueue("c1:m2", "r1", GROUP, [RenderedMessage(text="A2")])
        queue.enqueue("c1:m3", "r1", GROUP2, [RenderedMessage(text="B1")])

        assert worker.run_once() is True
        assert [m.text.splitlines()[-1] for _, m in sink.sent] == ["A1"]
        # A 目标令牌用完：A2 先不发，B1 照发
        assert worker.run_once() is True
        assert [m.text.splitlines()[-1] for _, m in sink.sent] == ["A1", "B1"]
        assert worker.run_once() is False
        assert queue.get(a1.id) is None
        pending = queue.list("pending")
        assert [j.message_id for j in pending] == ["c1:m2"]
        # 1 分钟后 A 目标恢复，A2 发出
        clock.advance(60)
        assert worker.run_once() is True
        assert [m.text.splitlines()[-1] for _, m in sink.sent] == ["A1", "B1", "A2"]

    def test_global_limit(self, queue, clock):
        sink = FakeSink()
        limiter = policy.RateLimiter(global_per_min=2, per_target_per_min=0)
        worker = DeliveryWorker(queue, sink, limiter=limiter, settings={"retry_max_attempts": 1}, clock=clock)
        for i, target in enumerate((GROUP, GROUP2, PRIVATE)):
            queue.enqueue(f"c1:m{i}", "r1", target, [RenderedMessage(text=str(i))])
        assert worker.run_once() is True
        assert worker.run_once() is True
        assert worker.run_once() is False
        assert len(sink.sent) == 2
        clock.advance(30)  # 2 条/分钟 → 30 秒回 1 个令牌
        assert worker.run_once() is True
        assert len(sink.sent) == 3

    def test_rate_limit_hot_reconfigure(self, queue, clock):
        sink = FakeSink()
        limiter = policy.RateLimiter(global_per_min=0, per_target_per_min=0)
        worker = DeliveryWorker(queue, sink, limiter=limiter, settings={"retry_max_attempts": 1}, clock=clock)
        for i in range(3):
            queue.enqueue(f"c1:m{i}", "r1", GROUP, [RenderedMessage(text=str(i))])
        assert worker.run_once() is True
        limiter.reconfigure(0, 1, clock())  # 从「不限」改成每目标 1 条/分钟：桶是空的，先等一个周期
        assert worker.run_once() is False
        clock.advance(60)
        assert worker.run_once() is True
        assert worker.run_once() is False
        clock.advance(60)
        assert worker.run_once() is True
        assert len(sink.sent) == 3

    def test_limited_jobs_dont_spin_in_thread(self, queue, clock):
        sink = FakeSink()
        limiter = policy.RateLimiter(global_per_min=0, per_target_per_min=1)
        worker = DeliveryWorker(
            queue, sink, limiter=limiter, settings={"retry_max_attempts": 1}, poll_interval=0.02
        )
        worker.start()
        try:
            queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="1")])
            queue.enqueue("c1:m2", "r1", GROUP, [RenderedMessage(text="2")])
            worker.wake()
            deadline = time.time() + 2
            while time.time() < deadline and len(sink.sent) < 1:
                time.sleep(0.01)
            time.sleep(0.1)
            assert len(sink.sent) == 1  # 第二条被限流，线程没有乱发也没有崩
            assert worker.running is True
            assert queue.counts()["pending"] == 1
        finally:
            worker.stop()


# ============================================================
# 6. 活动记录
# ============================================================


class TestActivityLog:
    def test_record_and_list_fields(self, store):
        log = ActivityLog(store, clock=Clock())
        log.record("forwarded", True, "消息已发到 NapCat · 群聊 · 123", {"message_id": "c1:m1"}, ts=1000.0)
        events = log.list()
        assert len(events) == 1
        ev = events[0]
        assert ev == {
            "ts": 1000.0,
            "kind": "forwarded",
            "kind_text": "已转发",
            "ok": True,
            "summary": "消息已发到 NapCat · 群聊 · 123",
            "detail": {"message_id": "c1:m1"},
        }

    def test_newest_first_and_limit(self, store):
        log = ActivityLog(store)
        for i in range(5):
            log.record("received", True, f"消息 {i}", ts=1000.0 + i)
        assert [e["summary"] for e in log.list()] == [f"消息 {i}" for i in range(4, -1, -1)]
        assert [e["summary"] for e in log.list(limit=2)] == ["消息 4", "消息 3"]

    def test_filters_kind_ok_and_keyword(self, store):
        log = ActivityLog(store)
        log.record("received", True, "收到 阿明 的 文本", ts=1)
        log.record("forwarded", True, "消息已发到 NapCat · 群聊 · 123", ts=2)
        log.record("failed", False, "发送失败（NapCat · 群聊 · 123）：100% 超时", ts=3)
        log.record("recovered", True, "连接断开后重连，补回 3 条消息", ts=4)

        assert [e["kind"] for e in log.list(kind="failed")] == ["failed"]
        assert [e["kind"] for e in log.list(ok=False)] == ["failed"]
        assert [e["kind"] for e in log.list(ok=True)] == ["recovered", "forwarded", "received"]
        assert [e["kind"] for e in log.list(q="阿明")] == ["received"]
        # 通配符按字面匹配，不会把 % 当任意字符
        assert [e["kind"] for e in log.list(q="100%")] == ["failed"]
        assert log.list(q="%") == [e for e in log.list() if "%" in e["summary"]]
        assert log.list(q="不存在") == []

    def test_ring_keeps_latest_events(self, store):
        log = ActivityLog(store, limit=5)
        for i in range(8):
            log.record("received", True, f"消息 {i}", ts=float(i))
        assert log.count() == 5
        assert [e["summary"] for e in log.list()] == [f"消息 {i}" for i in range(7, 2, -1)]

    def test_counters_accumulate_and_persist(self, tmp_path):
        s = Store(tmp_path / "state.db")
        log = ActivityLog(s)
        assert log.counters() == {"received": 0, "forwarded": 0, "failed": 0, "recovered": 0}
        log.record("received", True, "收到")
        log.record("received", True, "收到")
        log.record("forwarded", True, "已转发")
        log.record("failed", False, "发送失败")
        log.record("recovered", True, "补回 3 条", count=3)
        log.record("state", True, "在线")  # 状态事件不计数
        log.add_counter("duplicates", 2)
        assert log.counters() == {"received": 2, "forwarded": 1, "failed": 1, "recovered": 3}
        assert log.counter("duplicates") == 2
        s.close()

        s2 = Store(tmp_path / "state.db")
        assert ActivityLog(s2).counters() == {"received": 2, "forwarded": 1, "failed": 1, "recovered": 3}
        assert ActivityLog(s2).count() == 6
        s2.close()

    def test_unknown_kind_stored_as_state(self, store):
        log = ActivityLog(store)
        ev = log.record("bogus", True, "x")
        assert ev.kind == "state"
        assert log.list()[0]["kind_text"] == "状态变化"

    def test_kind_text_and_event_to_dict(self):
        assert kind_text("received") == "收到消息"
        assert kind_text("forwarded") == "已转发"
        assert kind_text("failed") == "发送失败"
        assert kind_text("recovered") == "断线补回"
        assert kind_text("state") == "状态变化"
        assert kind_text("nope") == "其他"
        ev = ActivityEvent(ts=1.0, kind="failed", ok=False, summary="x", detail={"a": 1})
        assert event_to_dict(ev) == {
            "ts": 1.0,
            "kind": "failed",
            "kind_text": "发送失败",
            "ok": False,
            "summary": "x",
            "detail": {"a": 1},
        }

    def test_recovery_detail_matches_report(self):
        report = RecoveryReport(
            ts=1000.0,
            reason="heartbeat_timeout",
            gap_seconds=130.0,
            conversations=1,
            recovered=3,
            conversations_detail=[{"chat_id": "u1", "chat_name": "阿明", "kind": "private", "count": 3}],
            note="",
            ok=True,
        )
        detail = recovery_detail(report)
        assert detail == {
            "reason": "heartbeat_timeout",
            "reason_text": "长时间没有收到数据，判定连接僵死",
            "gap_seconds": 130.0,
            "conversations": 1,
            "recovered": 3,
            "ok": True,
            "note": "",
            "conversations_detail": [{"chat_id": "u1", "chat_name": "阿明", "kind": "private", "count": 3}],
        }
        # 返回的是副本，改它不影响报告
        detail["conversations_detail"][0]["count"] = 99
        assert report.conversations_detail[0]["count"] == 3


# ============================================================
# 7. 告警（AstrBot 现有通知方式）
# ============================================================


class TestNotifier:
    def test_send_alert_through_astrbot(self):
        ctx = SinkCtx()
        n = AstrBotNotifier(ctx, "aiocqhttp:GroupMessage:999")
        assert isinstance(n, object)
        assert n.notify("测试告警") is True
        assert len(ctx.sent) == 1
        umo, chain = ctx.sent[0]
        assert umo == "aiocqhttp:GroupMessage:999"
        assert [type(p).__name__ for p in chain.chain] == ["Plain"]
        assert chain.chain[0].text == "测试告警"

    def test_target_callable_hot_swap(self):
        ctx = SinkCtx()
        target = [""]
        n = AstrBotNotifier(ctx, lambda: target[0])
        assert n.notify("x") is False  # 没配告警会话：不发
        target[0] = "aiocqhttp:GroupMessage:888"
        assert n.notify("x") is True
        assert ctx.sent[0][0] == "aiocqhttp:GroupMessage:888"

    def test_empty_text_or_target_returns_false(self):
        ctx = SinkCtx()
        assert AstrBotNotifier(ctx, "aiocqhttp:GroupMessage:1").notify("   ") is False
        assert AstrBotNotifier(ctx, "").notify("x") is False
        assert ctx.sent == []

    def test_send_failure_or_not_found_returns_false_without_raising(self):
        ctx = SinkCtx()
        ctx.error = RuntimeError("平台没连上")
        n = AstrBotNotifier(ctx, "aiocqhttp:GroupMessage:1")
        assert n.notify("x") is False

        ctx2 = SinkCtx()
        ctx2.result = False
        assert AstrBotNotifier(ctx2, "aiocqhttp:GroupMessage:1").notify("x") is False

    def test_submit_failure_returns_false(self):
        ctx = SinkCtx()
        coros = []

        def submit(coro):
            coros.append(coro)
            raise RuntimeError("事件循环不可用")

        n = AstrBotNotifier(ctx, "aiocqhttp:GroupMessage:1", submit=submit)
        assert n.notify("x") is False
        assert coros[0].cr_frame is None

    def test_submit_success(self):
        ctx = SinkCtx()
        n = AstrBotNotifier(ctx, "aiocqhttp:GroupMessage:1", submit=lambda coro: asyncio.run(coro))
        assert n.notify("x") is True
        assert len(ctx.sent) == 1

    def test_target_text(self):
        assert target_text(GROUP, "NapCat") == "NapCat · 群聊 · 123"
        assert target_text(PRIVATE) == "aiocqhttp · 私聊 · 789"

    def test_dead_letter_text(self):
        job = make_job(attempts=3, target=GROUP, message_id="c1:m1")
        text = dead_letter_text(job, "找不到 QQ 平台「aiocqhttp」，请检查 AstrBot 里的平台配置", platform_name="NapCat")
        assert "「抖音消息搬运」有消息没发出去" in text
        assert "发给：NapCat · 群聊 · 123" in text
        assert "原因：找不到 QQ 平台「aiocqhttp」，请检查 AstrBot 里的平台配置" in text
        assert "已尝试 3 次，不再重试" in text
        # 空原因也有兜底文字
        assert "原因：未知原因" in dead_letter_text(job, "  ")

    def test_needs_login_text(self):
        text = needs_login_text(SourceStatus(state="needs_login", nickname="搬运小号", last_error="登录已过期"))
        assert "抖音账号「搬运小号」登录已失效" in text
        assert "登录已过期" in text
        assert "重新扫码登录" in text
        plain = needs_login_text(SourceStatus(state="needs_login"))
        assert "抖音账号登录已失效" in plain
        assert "（）" not in plain


# ============================================================
# 8. 流水线：去重、活动、告警、状态、补拉
# ============================================================


class TestPipelineReliability:
    def _build(
        self,
        store,
        clock,
        *,
        routes=None,
        window=60,
        sink=None,
        settings=None,
        limiter=None,
        notifier=None,
        activity=None,
        on_enqueued=None,
    ):
        queue = DeliveryQueue(store, clock=clock)
        activity = activity or ActivityLog(store, clock=clock)
        dedupe = DedupeWindow(store, window, clock=clock)
        notifier = notifier if notifier is not None else FakeNotifier()
        pipeline = Pipeline(
            queue,
            routes if routes is not None else [make_route(targets=[GROUP])],
            dedupe=dedupe,
            activity=activity,
            notifier=notifier,
            platform_name={"aiocqhttp": "NapCat"}.get,
            on_enqueued=on_enqueued,
            clock=clock,
        )
        sink = sink or FakeSink()
        worker = DeliveryWorker(
            queue,
            sink,
            limiter=limiter,
            settings=settings or {"retry_max_attempts": 1, "retry_backoff_seconds": [5]},
            on_result=pipeline.on_delivery_result,
            clock=clock,
        )
        return pipeline, worker, sink, queue, activity, dedupe, notifier

    def test_implements_source_listener(self, store, clock):
        pipeline, *_ = self._build(store, clock)
        assert isinstance(pipeline, SourceListener)

    def test_duplicate_skipped_within_window_then_allowed_after(self, store, clock):
        pipeline, worker, sink, queue, activity, _, _ = self._build(store, clock)
        msg = make_msg(id="c1:m1")
        assert len(pipeline.handle(msg)) == 1
        assert pipeline.handle(msg) == []  # 窗口内重复 → 跳过
        assert activity.counter("duplicates") == 1
        assert activity.counter("received") == 1
        assert len(queue.list()) == 1
        assert worker.run_once() is True
        assert len(sink.sent) == 1
        # 发完之后窗口内再来同一条：仍跳过
        assert pipeline.handle(msg) == []
        assert activity.counter("duplicates") == 2
        # 窗口过了再来：重新转发
        clock.advance(60)
        assert len(pipeline.handle(msg)) == 1
        assert activity.counter("received") == 2

    def test_dedupe_disabled_when_window_zero(self, store, clock):
        pipeline, worker, _, _, activity, _, _ = self._build(store, clock, window=0)
        msg = make_msg(id="c1:m1")
        pipeline.handle(msg)
        worker.run_once()
        assert len(pipeline.handle(msg)) == 1
        assert activity.counter("duplicates") == 0

    def test_recovered_message_not_forwarded_but_remembered(self, store, clock):
        pipeline, _, _, queue, activity, dedupe, _ = self._build(store, clock)
        recovered = make_msg(id="c1:m9", recovered=True)
        assert pipeline.handle(recovered) == []
        assert queue.counts()["pending"] == 0
        assert dedupe.seen("c1:m9", clock()) is True
        assert activity.counter("received") == 0
        # 之后实时推送同一条（非补拉）：去重窗口内直接跳过，不会重发历史消息
        assert pipeline.handle(make_msg(id="c1:m9", recovered=False)) == []
        assert activity.counter("duplicates") == 1
        assert queue.counts()["pending"] == 0

    def test_recovered_report_recorded(self, store, clock):
        pipeline, _, _, _, activity, _, _ = self._build(store, clock)
        report = RecoveryReport(
            ts=1234.0,
            reason="heartbeat_timeout",
            gap_seconds=130.0,
            conversations=1,
            recovered=3,
            conversations_detail=[{"chat_id": "u1", "chat_name": "阿明", "kind": "private", "count": 3}],
            ok=True,
        )
        pipeline.on_recovered(report)
        events = activity.list(kind="recovered")
        assert len(events) == 1
        ev = events[0]
        assert ev["ts"] == 1234.0
        assert ev["kind_text"] == "断线补回"
        assert ev["ok"] is True
        assert ev["summary"] == report.summary()
        assert "长时间没有收到数据" in ev["summary"]
        assert "补回 3 条消息（1 个会话），只记录不转发" in ev["summary"]
        assert ev["detail"]["reason"] == "heartbeat_timeout"
        assert ev["detail"]["gap_seconds"] == 130.0
        assert ev["detail"]["conversations_detail"][0]["chat_name"] == "阿明"
        assert activity.counter("recovered") == 3

    def test_failed_recovery_report_recorded_not_ok(self, store, clock):
        pipeline, _, _, _, activity, _, _ = self._build(store, clock)
        report = RecoveryReport(reason="disconnect", note="补拉失败：网络错误", ok=False)
        pipeline.on_recovered(report)
        ev = activity.list(kind="recovered")[0]
        assert ev["ok"] is False
        assert "没有完成" in ev["summary"]
        assert ev["detail"]["note"] == "补拉失败：网络错误"
        assert activity.counter("recovered") == 0

    def test_no_route_hit_is_recorded(self, store, clock):
        pipeline, _, _, queue, activity, _, _ = self._build(store, clock, routes=[])
        assert pipeline.handle(make_msg()) == []
        assert queue.counts()["pending"] == 0
        ev = activity.list(kind="received")[0]
        assert ev["summary"] == "收到 阿明 的 文本，没有规则命中，未转发"
        assert ev["detail"]["routes"] == []
        assert ev["detail"]["jobs"] == 0

    def test_received_and_forwarded_events(self, store, clock):
        pipeline, worker, sink, _, activity, _, notifier = self._build(
            store, clock, routes=[make_route(targets=[GROUP, GROUP2])]
        )
        jobs = pipeline.handle(make_msg(id="c1:m1"))
        assert len(jobs) == 2
        received = activity.list(kind="received")[0]
        assert received["summary"] == "收到 阿明 的 文本，已加入发送队列（2 个目标）"
        assert received["detail"]["message_id"] == "c1:m1"
        assert received["detail"]["routes"] == ["r1"]
        assert received["detail"]["targets"] == [KEY_A, KEY_B]
        assert received["detail"]["jobs"] == 2
        assert activity.counter("received") == 1

        assert worker.run_once() is True
        assert worker.run_once() is True
        forwarded = activity.list(kind="forwarded")
        assert len(forwarded) == 2
        assert {e["summary"] for e in forwarded} == {
            "消息已发到 NapCat · 群聊 · 123",
            "消息已发到 NapCat · 群聊 · 456",
        }
        assert all(e["ok"] is True for e in forwarded)
        assert forwarded[0]["detail"]["target"] in (KEY_A, KEY_B)
        assert forwarded[0]["detail"]["attempts"] == 1
        assert activity.counters() == {"received": 1, "forwarded": 2, "failed": 0, "recovered": 0}
        assert notifier.notes == []

    def test_group_message_summary_uses_names_not_ids(self, store, clock):
        pipeline, _, _, _, activity, _, _ = self._build(store, clock)
        group_msg = make_msg(
            id="g1:m1",
            chat_kind="group",
            chat_id="9001",
            chat_name="福利群",
            sender_id="4001",
            sender_name="小红",
        )
        pipeline.handle(group_msg)
        summary = activity.list(kind="received")[0]["summary"]
        assert summary == "收到 福利群 · 小红 的 文本，已加入发送队列（1 个目标）"
        assert "9001" not in summary and "4001" not in summary

    def test_dead_letter_records_failed_event_and_alerts_once(self, store, clock):
        sink = FakeSink()
        sink.fail_times = 99
        pipeline, worker, _, queue, activity, _, notifier = self._build(
            store,
            clock,
            sink=sink,
            settings={"retry_max_attempts": 2, "retry_backoff_seconds": [5]},
        )
        pipeline.handle(make_msg(id="c1:m1"))
        job = queue.list("pending")[0]

        worker.run_once()  # 第 1 次失败 → 重试
        assert notifier.notes == []
        assert activity.list(kind="failed") == []
        clock.advance(5)
        worker.run_once()  # 第 2 次失败 → 死信
        assert queue.get(job.id).status == "failed"
        failed = activity.list(kind="failed")
        assert len(failed) == 1
        assert failed[0]["ok"] is False
        assert failed[0]["summary"] == "发送失败（NapCat · 群聊 · 123）：模拟发送失败"
        assert failed[0]["detail"]["message_id"] == "c1:m1"
        assert failed[0]["detail"]["target"] == KEY_A
        assert failed[0]["detail"]["attempts"] == 2
        assert failed[0]["detail"]["error"] == "模拟发送失败"
        assert len(notifier.notes) == 1
        note = notifier.notes[0]
        assert "有消息没发出去" in note
        assert "发给：NapCat · 群聊 · 123" in note
        assert "原因：模拟发送失败" in note
        assert "已尝试 2 次，不再重试" in note
        assert activity.counters() == {"received": 1, "forwarded": 0, "failed": 1, "recovered": 0}
        # 死信不再重发，也不会重复告警
        clock.advance(1000)
        assert worker.run_once() is False
        assert len(notifier.notes) == 1

    def test_notifier_exception_does_not_break_pipeline(self, store, clock):
        class BoomNotifier:
            def notify(self, text):
                raise RuntimeError("通知炸了")

        sink = FakeSink()
        sink.fail_times = 1
        pipeline, worker, _, _, activity, _, _ = self._build(store, clock, sink=sink, notifier=BoomNotifier())
        pipeline.handle(make_msg())
        worker.run_once()
        assert len(activity.list(kind="failed")) == 1

    def test_status_events_and_needs_login_alert_once(self, store, clock):
        pipeline, _, _, _, activity, _, notifier = self._build(store, clock)
        pipeline.on_status(SourceStatus(state="logging_in"))
        pipeline.on_status(SourceStatus(state="online", nickname="搬运小号"))
        pipeline.on_status(SourceStatus(state="online", nickname="搬运小号"))  # 重复上报不重复记
        states = activity.list(kind="state")
        assert [e["summary"] for e in states] == ["抖音账号「搬运小号」：在线", "抖音账号：正在登录"]
        assert [e["ok"] for e in states] == [True, True]
        assert notifier.notes == []

        pipeline.on_status(SourceStatus(state="needs_login", nickname="搬运小号", last_error="登录已过期"))
        pipeline.on_status(SourceStatus(state="needs_login", nickname="搬运小号", last_error="登录已过期"))
        states = activity.list(kind="state")
        assert states[0]["ok"] is False
        assert states[0]["summary"] == "抖音账号「搬运小号」：需要重新登录（登录已过期）"
        assert states[0]["detail"]["state"] == "needs_login"
        assert len(notifier.notes) == 1
        assert "抖音账号「搬运小号」登录已失效" in notifier.notes[0]
        assert "登录已过期" in notifier.notes[0]

        # 重新上线后再次失效：再告警一次
        pipeline.on_status(SourceStatus(state="online", nickname="搬运小号"))
        pipeline.on_status(SourceStatus(state="needs_login", nickname="搬运小号", last_error="登录已过期"))
        assert len(notifier.notes) == 2

    def test_on_enqueued_called_only_when_jobs_added(self, store, clock):
        calls = []
        pipeline, _, _, _, _, _, _ = self._build(
            store, clock, routes=[], on_enqueued=lambda: calls.append(1)
        )
        pipeline.handle(make_msg())
        assert calls == []
        pipeline2, _, _, _, _, _, _ = self._build(store, clock, on_enqueued=lambda: calls.append(2))
        pipeline2.handle(make_msg(id="c1:m2"))
        assert calls == [2]

    def test_prune_via_pipeline(self, store, clock):
        pipeline, _, _, _, _, dedupe, _ = self._build(store, clock, routes=[])
        pipeline.handle(make_msg(id="c1:m1"))
        clock.advance(100)
        assert pipeline.prune() == 1
        assert dedupe.seen("c1:m1", clock()) is False

    def test_auto_prune_after_many_messages(self, store, clock):
        pipeline, _, _, _, _, _, _ = self._build(store, clock, routes=[], window=60)
        for i in range(5):
            pipeline.handle(make_msg(id=f"c1:m{i}"))
        clock.advance(100)
        for i in range(5, 105):
            pipeline.handle(make_msg(id=f"c1:m{i}"))
        # 第 100 条触发自动清理，过期的 5 个键被删掉
        assert store.query("SELECT COUNT(*) AS n FROM sent_keys")[0]["n"] == 100


# ============================================================
# 9. 端到端：假来源 → 流水线 → 投递线程 → 假去向
# ============================================================


class TestReliabilityEndToEnd:
    def _wait(self, pred, timeout=3.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if pred():
                return True
            time.sleep(0.01)
        return pred()

    def test_source_to_sink_with_events_and_recovery(self, store):
        clock = Clock()
        queue = DeliveryQueue(store, clock=clock)
        activity = ActivityLog(store, clock=clock)
        dedupe = DedupeWindow(store, 60, clock=clock)
        notifier = FakeNotifier()
        sink = FakeSink()
        routes = [make_route(targets=[GROUP, GROUP2])]
        worker_holder = {}

        def wake():
            w = worker_holder.get("worker")
            if w is not None:
                w.wake()

        pipeline = Pipeline(
            queue,
            routes,
            dedupe=dedupe,
            activity=activity,
            notifier=notifier,
            platform_name={"aiocqhttp": "NapCat"}.get,
            on_enqueued=wake,
            clock=clock,
        )
        worker = DeliveryWorker(
            queue,
            sink,
            limiter=policy.RateLimiter(global_per_min=0, per_target_per_min=0),
            settings={"retry_max_attempts": 1, "retry_backoff_seconds": [5]},
            on_result=pipeline.on_delivery_result,
            clock=clock,
            poll_interval=30.0,
        )
        worker_holder["worker"] = worker
        source = FakeSource(pipeline)
        source.start()
        worker.start()
        try:
            source.emit(make_msg(id="c1:m1", text="第一条"))
            source.emit(make_msg(id="c1:m1", text="第一条"))  # 重复推送
            assert self._wait(lambda: len(sink.sent) == 2)
            # 补拉：历史消息不转发，补拉报告记一条活动
            source.emit(make_msg(id="c1:old", text="旧消息", recovered=True))
            report = RecoveryReport(
                ts=clock(),
                reason="server_close",
                gap_seconds=60.0,
                conversations=1,
                recovered=1,
                conversations_detail=[{"chat_id": "u1", "chat_name": "阿明", "kind": "private", "count": 1}],
            )
            source.emit_recovery(report)
            source.set_status(SourceStatus(state="online", nickname="搬运小号"))
            assert self._wait(lambda: len(activity.list(kind="recovered")) == 1)
        finally:
            worker.stop()
            source.stop()

        assert len(sink.sent) == 2
        assert activity.counters() == {"received": 1, "forwarded": 2, "failed": 0, "recovered": 1}
        assert activity.counter("duplicates") == 1
        assert len(activity.list(kind="recovered")) == 1
        assert len(activity.list(kind="state")) == 1
        assert notifier.notes == []

    def test_restart_resumes_pending_and_keeps_dedupe(self, tmp_path):
        path = tmp_path / "state.db"
        clock = Clock()
        s1 = Store(path)
        q1 = DeliveryQueue(s1, clock=clock)
        Pipeline(
            q1,
            [make_route(targets=[GROUP])],
            dedupe=DedupeWindow(s1, 60, clock=clock),
            activity=ActivityLog(s1, clock=clock),
            clock=clock,
        ).handle(make_msg(id="c1:m1"))
        s1.close()

        s2 = Store(path)
        q2 = DeliveryQueue(s2, clock=clock)
        activity2 = ActivityLog(s2, clock=clock)
        sink = FakeSink()
        worker = DeliveryWorker(
            q2, sink, settings={"retry_max_attempts": 1}, clock=clock, on_result=lambda job, ok, err: None
        )
        assert worker.run_once() is True
        assert len(sink.sent) == 1
        assert q2.counts() == {"pending": 0, "sending": 0, "failed": 0}
        assert activity2.counter("received") == 1  # 之前的活动还在
        # 去重键也还在：重启后同一条消息仍被挡掉
        pipeline2 = Pipeline(q2, [make_route(targets=[GROUP])], dedupe=DedupeWindow(s2, 60, clock=clock), clock=clock)
        assert pipeline2.handle(make_msg(id="c1:m1")) == []
        s2.close()

    def test_disconnect_recovery_only_records(self, store):
        clock = Clock()
        queue = DeliveryQueue(store, clock=clock)
        activity = ActivityLog(store, clock=clock)
        notifier = FakeNotifier()
        pipeline = Pipeline(
            queue,
            [make_route(targets=[GROUP])],
            dedupe=DedupeWindow(store, 60, clock=clock),
            activity=activity,
            notifier=notifier,
            clock=clock,
        )
        source = FakeSource(pipeline)
        # 断线重连：补拉回来 2 条旧消息 + 一份补拉报告
        source.emit(make_msg(id="c1:old1", recovered=True))
        source.emit(make_msg(id="c1:old2", recovered=True))
        source.emit_recovery(RecoveryReport(reason="disconnect", gap_seconds=125.0, conversations=1, recovered=2))
        assert queue.counts()["pending"] == 0
        ev = activity.list(kind="recovered")[0]
        assert "连接断开后重连" in ev["summary"]
        assert "离线约 2 分 5 秒" in ev["summary"]
        assert "补回 2 条消息" in ev["summary"]
        assert ev["detail"]["recovered"] == 2
        assert activity.counters()["forwarded"] == 0
        assert activity.counters()["recovered"] == 2
        assert notifier.notes == []

    def test_dead_letter_alert_in_background_thread(self, store):
        clock = Clock()
        queue = DeliveryQueue(store, clock=clock)
        activity = ActivityLog(store, clock=clock)
        notifier = FakeNotifier()
        sink = FakeSink()
        sink.fail_times = 5
        pipeline = Pipeline(
            queue,
            [make_route(targets=[GROUP])],
            activity=activity,
            notifier=notifier,
            platform_name={"aiocqhttp": "NapCat"}.get,
            clock=clock,
        )
        worker = DeliveryWorker(
            queue,
            sink,
            settings={"retry_max_attempts": 1, "retry_backoff_seconds": [5]},
            on_result=pipeline.on_delivery_result,
            clock=clock,
            poll_interval=0.02,
        )
        worker.start()
        try:
            pipeline.handle(make_msg(id="c1:m1"))
            worker.wake()
            assert self._wait(lambda: len(notifier.notes) == 1)
        finally:
            worker.stop()
        assert len(activity.list(kind="failed")) == 1
        assert queue.counts()["failed"] == 1
        assert "有消息没发出去" in notifier.notes[0]

    def test_alert_disabled_when_no_alert_target(self, store):
        # AstrBotNotifier 没配告警会话：不发送，也不影响失败记录
        ctx = SinkCtx()
        notifier = AstrBotNotifier(ctx, "")
        sink = FakeSink()
        sink.fail_times = 1
        clock = Clock()
        queue = DeliveryQueue(store, clock=clock)
        activity = ActivityLog(store, clock=clock)
        pipeline = Pipeline(queue, [make_route(targets=[GROUP])], activity=activity, notifier=notifier, clock=clock)
        worker = DeliveryWorker(
            queue,
            sink,
            settings={"retry_max_attempts": 1},
            on_result=pipeline.on_delivery_result,
            clock=clock,
        )
        pipeline.handle(make_msg())
        worker.run_once()
        assert len(activity.list(kind="failed")) == 1
        assert ctx.sent == []

    def test_alert_target_configured_sends_through_astrbot(self, store):
        ctx = SinkCtx()
        notifier = AstrBotNotifier(ctx, "aiocqhttp:GroupMessage:999")
        sink = FakeSink()
        sink.fail_times = 1
        clock = Clock()
        queue = DeliveryQueue(store, clock=clock)
        pipeline = Pipeline(
            queue,
            [make_route(targets=[GROUP])],
            activity=ActivityLog(store, clock=clock),
            notifier=notifier,
            platform_name={"aiocqhttp": "NapCat"}.get,
            clock=clock,
        )
        worker = DeliveryWorker(
            queue,
            sink,
            settings={"retry_max_attempts": 1},
            on_result=pipeline.on_delivery_result,
            clock=clock,
        )
        pipeline.handle(make_msg())
        worker.run_once()
        assert len(ctx.sent) == 1
        umo, chain = ctx.sent[0]
        assert umo == "aiocqhttp:GroupMessage:999"
        text = chain.chain[0].text
        assert "发给：NapCat · 群聊 · 123" in text
        assert "原因：模拟发送失败" in text

    def test_default_settings_are_sane(self):
        settings = defaults.default_settings()
        assert settings["retry_max_attempts"] == 3
        assert settings["retry_backoff_seconds"] == [5, 30, 120]
        assert settings["rate_limit_per_target_per_min"] == 10
        assert settings["rate_limit_global_per_min"] == 30
        assert settings["dedupe_window_seconds"] == 86400
        # 默认设置下：失败 3 次内会重试，第 3 次失败进死信
        limiter = policy.RateLimiter(settings["rate_limit_global_per_min"], settings["rate_limit_per_target_per_min"])
        assert limiter.wait_time("t1", 1000.0) == 0.0

"""2.0 第 4 步验收：QQ 投递（持久化队列、投递线程、AstrBot 发送端、假来源 → 假去向端到端）。"""

from __future__ import annotations

import asyncio
import threading
import time
import types
from datetime import datetime

import pytest

from douyin_mover.app.pipeline import Pipeline
from douyin_mover.core.model import (
    DeliveryJob,
    IncomingMessage,
    Match,
    Media,
    RenderedMessage,
    Route,
    Source,
    SourceRef,
    TargetRef,
)
from douyin_mover.delivery.ports import PlatformInfo, QqSink, SendError
from douyin_mover.delivery.queue import DeliveryQueue
from douyin_mover.delivery.sender import AstrBotQqSink, platform_infos, split_text, umo_of
from douyin_mover.delivery.worker import DeliveryWorker, error_text
from douyin_mover.store import Store
from tests.v2_fakes import FakeSink, FakeSource

GROUP = TargetRef(adapter_id="aiocqhttp", kind="group", target_id="123")
GROUP2 = TargetRef(adapter_id="aiocqhttp", kind="group", target_id="456")
PRIVATE = TargetRef(adapter_id="aiocqhttp", kind="private", target_id="789")


def wait_until(pred, timeout=3.0, interval=0.01):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(interval)
    return pred()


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


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "state.db")
    yield s
    s.close()


@pytest.fixture
def queue(store):
    return DeliveryQueue(store)


# ============================================================
# 1. 存储与队列
# ============================================================


class TestStore:
    def test_kv_and_schema_version(self, tmp_path):
        s = Store(tmp_path / "state.db")
        assert s.get_kv("schema_version") == "4"
        assert s.get_kv("missing") is None
        assert s.get_kv("missing", "d") == "d"
        s.set_kv("k", "v")
        s.set_kv("k", "v2")
        assert s.get_kv("k") == "v2"
        s.close()
        # 重新打开数据还在
        s2 = Store(tmp_path / "state.db")
        assert s2.get_kv("k") == "v2"
        s2.close()

    def test_newer_schema_is_refused(self, tmp_path):
        path = tmp_path / "state.db"
        s = Store(path)
        s.set_kv("schema_version", "99")
        s.close()
        with pytest.raises(RuntimeError, match="比当前程序支持的版本"):
            Store(path)

    def test_transaction_rolls_back_on_error(self, store):
        with pytest.raises(ValueError, match="boom"), store.transaction() as conn:
            conn.execute("INSERT INTO kv (key, value) VALUES ('a', '1')")
            raise ValueError("boom")
        assert store.get_kv("a") is None


class TestQueue:
    def test_enqueue_persists_across_restart(self, tmp_path):
        path = tmp_path / "state.db"
        s = Store(path)
        q = DeliveryQueue(s)
        job = q.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="你好", media=[Media(type="image", url="https://i/1.jpg")])])
        assert job is not None and job.id.startswith("job_")
        assert job.status == "pending" and job.attempts == 0 and job.last_error == ""
        s.close()

        s2 = Store(path)
        q2 = DeliveryQueue(s2)
        jobs = q2.list()
        assert len(jobs) == 1
        back = jobs[0]
        assert back.id == job.id
        assert back.message_id == "c1:m1"
        assert back.route_id == "r1"
        assert back.target == GROUP
        assert back.payload == [RenderedMessage(text="你好", media=[Media(type="image", url="https://i/1.jpg")])]
        assert back.attempts == 0 and back.status == "pending"
        assert q2.counts() == {"pending": 1, "sending": 0, "failed": 0}
        s2.close()

    def test_enqueue_dedupes_same_message_and_target(self, queue):
        first = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        assert first is not None
        assert queue.enqueue("c1:m1", "r2", GROUP, [RenderedMessage(text="a")]) is None
        assert queue.enqueue("c1:m1", "r1", GROUP2, [RenderedMessage(text="a")]) is not None
        assert queue.enqueue("c1:m1", "r1", PRIVATE, [RenderedMessage(text="a")]) is not None
        assert queue.enqueue("c1:m2", "r1", GROUP, [RenderedMessage(text="b")]) is not None
        assert queue.counts()["pending"] == 4

    def test_enqueue_skips_empty_input(self, queue):
        assert queue.enqueue("", "r1", GROUP, [RenderedMessage(text="a")]) is None
        assert queue.enqueue("   ", "r1", GROUP, [RenderedMessage(text="a")]) is None
        assert queue.enqueue("c1:m1", "r1", GROUP, []) is None
        assert queue.counts()["pending"] == 0

    def test_failed_job_blocks_duplicate_enqueue(self, queue):
        job = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        claimed = queue.claim_next()
        assert claimed.id == job.id
        queue.mark_failed(job.id, "模拟失败")
        assert queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")]) is None
        assert queue.counts()["failed"] == 1

    def test_claim_next_order_status_and_attempts(self, queue):
        now = [1000.0]
        q = DeliveryQueue(queue.store, clock=lambda: now[0])
        first = q.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="1")])
        now[0] = 1001.0
        second = q.enqueue("c1:m2", "r1", GROUP, [RenderedMessage(text="2")])
        assert q.claim_next(1001.0).id == first.id
        assert q.counts() == {"pending": 1, "sending": 1, "failed": 0}
        # 发送中的任务不会被再次取出
        claimed = q.claim_next(1001.0)
        assert claimed.id == second.id and claimed.attempts == 1
        assert q.claim_next(1001.0) is None
        assert q.get(first.id).attempts == 1
        assert q.get(first.id).status == "sending"
        q.mark_done(first.id)
        assert q.get(first.id) is None
        assert q.list("sending")[0].id == second.id

    def test_claim_next_respects_next_at(self, queue):
        queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        assert queue.claim_next(now=0.0) is None  # 还没到期
        assert queue.claim_next(now=time.time() + 1) is not None

    def test_mark_failed_and_missing_job(self, queue):
        job = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        queue.claim_next()
        failed = queue.mark_failed(job.id, "平台未加载")
        assert failed.status == "failed"
        assert failed.last_error == "平台未加载"
        assert failed.attempts == 1
        assert queue.mark_failed("nope", "x") is None
        assert queue.list("failed")[0].id == job.id

    def test_requeue_stale_sending_after_crash(self, tmp_path):
        path = tmp_path / "state.db"
        s = Store(path)
        q = DeliveryQueue(s)
        job = q.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        q.claim_next()  # 模拟发送中进程退出
        s.close()

        s2 = Store(path)
        q2 = DeliveryQueue(s2)
        assert q2.counts()["sending"] == 1
        assert q2.requeue_stale() == 1
        assert q2.counts() == {"pending": 1, "sending": 0, "failed": 0}
        again = q2.claim_next(time.time() + 1)
        assert again.id == job.id and again.attempts == 2
        # 再次卡在发送中 → 还能放回；放回后没有发送中的任务了
        assert q2.requeue_stale() == 1
        assert q2.requeue_stale() == 0
        assert q2.counts() == {"pending": 1, "sending": 0, "failed": 0}
        s2.close()

    def test_list_limit(self, queue):
        for i in range(5):
            queue.enqueue(f"c1:m{i}", "r1", GROUP, [RenderedMessage(text=str(i))])
        assert len(queue.list(limit=2)) == 2
        assert [j.message_id for j in queue.list()] == [f"c1:m{i}" for i in range(5)]


# ============================================================
# 2. 投递线程
# ============================================================


class TestWorker:
    def test_run_once_sends_and_marks_done(self, queue):
        sink = FakeSink()
        worker = DeliveryWorker(queue, sink)
        queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a"), RenderedMessage(text="b")])
        assert worker.run_once() is True
        assert sink.sent == [(GROUP, RenderedMessage(text="a")), (GROUP, RenderedMessage(text="b"))]
        assert queue.counts() == {"pending": 0, "sending": 0, "failed": 0}
        assert worker.snapshot()["sent"] == 1
        assert worker.snapshot()["failed"] == 0
        assert worker.run_once() is False

    def test_failure_marks_failed_and_worker_keeps_going(self, queue):
        sink = FakeSink()
        sink.fail_times = 1
        results = []
        worker = DeliveryWorker(
            queue,
            sink,
            settings={"retry_max_attempts": 1},
            on_result=lambda job, ok, err: results.append((job.message_id, ok, err)),
        )
        job1 = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        queue.enqueue("c1:m2", "r1", GROUP, [RenderedMessage(text="b")])
        assert worker.run_once() is True
        failed = queue.get(job1.id)
        assert failed.status == "failed"
        assert failed.last_error == "模拟发送失败"
        assert failed.attempts == 1
        assert sink.sent == []
        assert results == [("c1:m1", False, "模拟发送失败")]
        assert worker.snapshot()["failed"] == 1
        assert worker.snapshot()["last_error"] == "模拟发送失败"

        assert worker.run_once() is True
        assert [m.text for _, m in sink.sent] == ["b"]
        assert results[-1] == ("c1:m2", True, "")
        assert worker.snapshot()["sent"] == 1

    def test_unexpected_exception_is_contained(self, queue):
        class BoomSink:
            def send(self, target, message):
                raise RuntimeError("")

            def platforms(self):
                return []

        worker = DeliveryWorker(queue, BoomSink(), settings={"retry_max_attempts": 1})
        job = queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        assert worker.run_once() is True
        assert queue.get(job.id).last_error == "RuntimeError"
        assert worker.snapshot()["failed"] == 1

    def test_callback_error_does_not_break_delivery(self, queue):
        sink = FakeSink()
        calls = []

        def bad_callback(job, ok, err):
            calls.append(ok)
            raise RuntimeError("callback boom")

        worker = DeliveryWorker(queue, sink, on_result=bad_callback)
        queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        assert worker.run_once() is True
        assert calls == [True]
        assert len(sink.sent) == 1
        assert queue.counts()["pending"] == 0

    def test_error_text(self):
        assert error_text(SendError("目标不存在")) == "目标不存在"
        assert error_text(SendError("")) == "发送失败"
        assert error_text(RuntimeError()) == "RuntimeError"

    def test_background_thread_start_stop_and_wake(self, queue):
        sink = FakeSink()
        worker = DeliveryWorker(queue, sink, poll_interval=30.0)
        assert worker.running is False
        worker.stop()  # 未启动也能停
        worker.start()
        worker.start()  # 重复启动无副作用
        assert worker.running is True
        queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
        worker.wake()
        assert wait_until(lambda: len(sink.sent) == 1)
        assert worker.snapshot()["sent"] == 1
        worker.stop()
        assert worker.running is False
        assert worker.snapshot()["running"] is False
        # 停了以后不再消费
        queue.enqueue("c1:m2", "r1", GROUP, [RenderedMessage(text="b")])
        time.sleep(0.05)
        assert len(sink.sent) == 1

    def test_thread_keeps_working_after_queue_error(self, queue):
        class FlakyQueue:
            def __init__(self, real):
                self.real = real
                self.calls = 0

            def claim_next(self, now=None, *, allow=None):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("db busy")
                return self.real.claim_next(now, allow=allow)

            def mark_done(self, job_id):
                return self.real.mark_done(job_id)

            def mark_failed(self, job_id, error, now=None):
                return self.real.mark_failed(job_id, error, now=now)

            def next_due(self, now=None):
                return None

        sink = FakeSink()
        worker = DeliveryWorker(FlakyQueue(queue), sink, poll_interval=0.01)
        worker.start()
        try:
            queue.enqueue("c1:m1", "r1", GROUP, [RenderedMessage(text="a")])
            assert wait_until(lambda: len(sink.sent) == 1)
        finally:
            worker.stop()


# ============================================================
# 3. AstrBot 发送端
# ============================================================


class SinkContext:
    """模拟 AstrBot Context：记录 send_message 调用，可注入失败或「找不到平台」。"""

    def __init__(self):
        self.sent: list[tuple[str, object]] = []
        self.fail_with: Exception | None = None
        self.not_found = False
        self.platform_manager = None

    async def send_message(self, umo, chain):
        if self.fail_with is not None:
            raise self.fail_with
        if self.not_found:
            return False
        self.sent.append((umo, chain))
        return True


class TestAstrBotSink:
    def test_umo_of(self):
        assert umo_of(GROUP) == "aiocqhttp:GroupMessage:123"
        assert umo_of(PRIVATE) == "aiocqhttp:FriendMessage:789"
        with pytest.raises(SendError) as ei:
            umo_of(TargetRef(adapter_id="a", kind="channel", target_id="1"))
        assert ei.value.retryable is False

    def test_sink_implements_port(self):
        assert isinstance(AstrBotQqSink(SinkContext()), QqSink)

    def test_send_text_group_and_private(self):
        ctx = SinkContext()
        sink = AstrBotQqSink(ctx)
        sink.send(GROUP, RenderedMessage(text="[抖音] 阿明 · 14:32\n你好"))
        sink.send(PRIVATE, RenderedMessage(text="私聊"))
        assert [umo for umo, _ in ctx.sent] == ["aiocqhttp:GroupMessage:123", "aiocqhttp:FriendMessage:789"]
        chain = ctx.sent[0][1]
        assert len(chain.chain) == 1
        assert type(chain.chain[0]).__name__ == "Plain"
        assert chain.chain[0].text == "[抖音] 阿明 · 14:32\n你好"

    def test_send_media_batches_and_types(self):
        ctx = SinkContext()
        sink = AstrBotQqSink(ctx, max_media_per_batch=2)
        msg = RenderedMessage(
            text="标题",
            media=[
                Media(type="image", url="https://i/1.jpg"),
                Media(type="emoji", url="https://e/1.gif"),
                Media(type="video", url="https://v/1.mp4"),
                Media(type="image", url="https://i/2.jpg"),
                Media(type="voice", url="https://a/1.mp3"),
                Media(type="image", url=""),
            ],
        )
        sink.send(GROUP, msg)
        assert len(ctx.sent) == 3
        first = ctx.sent[0][1].chain
        assert [type(p).__name__ for p in first] == ["Plain", "Image", "Image"]
        assert first[0].text == "标题"
        assert first[1].file == "https://i/1.jpg"
        assert first[2].file == "https://e/1.gif"
        second = ctx.sent[1][1].chain
        assert [type(p).__name__ for p in second] == ["Video", "Image"]
        assert second[0].file == "https://v/1.mp4"
        assert second[1].file == "https://i/2.jpg"
        third = ctx.sent[2][1].chain
        assert [type(p).__name__ for p in third] == ["Plain"]
        assert third[0].text == "语音：https://a/1.mp3"

    def test_media_only_message_has_no_empty_text_part(self):
        ctx = SinkContext()
        sink = AstrBotQqSink(ctx)
        sink.send(GROUP, RenderedMessage(text="", media=[Media(type="image", url="https://i/1.jpg")]))
        assert [type(p).__name__ for p in ctx.sent[0][1].chain] == ["Image"]

    def test_empty_message_raises_non_retryable(self):
        sink = AstrBotQqSink(SinkContext())
        with pytest.raises(SendError) as ei:
            sink.send(GROUP, RenderedMessage())
        assert ei.value.retryable is False
        with pytest.raises(SendError):
            sink.send(GROUP, RenderedMessage(text="", media=[Media(type="image", url="")]))

    def test_send_failure_wrapped_as_retryable_send_error(self):
        ctx = SinkContext()
        ctx.fail_with = RuntimeError("平台 aiocqhttp 不存在")
        sink = AstrBotQqSink(ctx)
        with pytest.raises(SendError) as ei:
            sink.send(GROUP, RenderedMessage(text="hi"))
        assert "平台 aiocqhttp 不存在" in str(ei.value)
        assert ei.value.retryable is True

    def test_send_failure_with_empty_message(self):
        ctx = SinkContext()
        ctx.fail_with = RuntimeError("")
        sink = AstrBotQqSink(ctx)
        with pytest.raises(SendError) as ei:
            sink.send(GROUP, RenderedMessage(text="hi"))
        assert str(ei.value) == "RuntimeError"

    def test_submit_receives_coroutine(self):
        ctx = SinkContext()
        seen = []

        def submit(coro):
            seen.append(coro)
            return asyncio.run(coro)

        sink = AstrBotQqSink(ctx, submit=submit)
        sink.send(GROUP, RenderedMessage(text="hi"))
        assert len(seen) == 1
        assert len(ctx.sent) == 1

    def test_submit_failure_closes_coroutine(self):
        ctx = SinkContext()
        coros = []

        def submit(coro):
            coros.append(coro)
            raise RuntimeError("事件循环不可用")

        sink = AstrBotQqSink(ctx, submit=submit)
        with pytest.raises(SendError, match="事件循环不可用"):
            sink.send(GROUP, RenderedMessage(text="hi"))
        assert coros[0].cr_frame is None  # 已关闭，不会报 never awaited

    def test_platforms_from_platform_manager(self):
        ctx = SinkContext()
        inst1 = types.SimpleNamespace(metadata={"id": "aiocqhttp", "type": "aiocqhttp", "name": "NapCat"}, config={})
        inst2 = types.SimpleNamespace(metadata=types.SimpleNamespace(id="qq_official", type="qq_official", name=""), config={})
        inst3 = types.SimpleNamespace(config={"id": "cfg_only", "type": "aiocqhttp", "name": "配置里的名字"})
        inst4 = types.SimpleNamespace(config={})
        ctx.platform_manager = types.SimpleNamespace(get_insts=lambda: [inst1, inst2, inst3, inst4])
        assert platform_infos(ctx) == [
            PlatformInfo(id="aiocqhttp", name="NapCat", type="aiocqhttp"),
            PlatformInfo(id="qq_official", name="qq_official", type="qq_official"),
            PlatformInfo(id="cfg_only", name="配置里的名字", type="aiocqhttp"),
        ]
        assert AstrBotQqSink(ctx).platforms() == platform_infos(ctx)

    def test_platforms_missing_or_broken_manager(self):
        ctx = SinkContext()
        assert platform_infos(ctx) == []
        assert AstrBotQqSink(ctx).platforms() == []

        def boom():
            raise RuntimeError("no manager")

        ctx.platform_manager = types.SimpleNamespace(get_insts=boom)
        assert platform_infos(ctx) == []

    def test_platform_not_found_returning_false_is_failure(self):
        ctx = SinkContext()
        ctx.not_found = True
        sink = AstrBotQqSink(ctx)
        with pytest.raises(SendError) as ei:
            sink.send(GROUP, RenderedMessage(text="hi"))
        assert ei.value.retryable is False
        assert "找不到 QQ 平台「aiocqhttp」" in str(ei.value)
        assert ctx.sent == []

    def test_qq_official_splits_one_media_per_message(self):
        ctx = SinkContext()
        ctx.platform_manager = types.SimpleNamespace(
            get_insts=lambda: [
                types.SimpleNamespace(metadata={"id": "aiocqhttp", "type": "qq_official", "name": "官方机器人"})
            ]
        )
        sink = AstrBotQqSink(ctx, max_media_per_batch=9)
        msg = RenderedMessage(
            text="标题",
            media=[
                Media(type="image", url="https://i/1.jpg"),
                Media(type="image", url="https://i/2.jpg"),
                Media(type="video", url="https://v/1.mp4"),
            ],
        )
        assert sink.media_per_message(GROUP) == 1
        sink.send(GROUP, msg)
        assert len(ctx.sent) == 3
        first = ctx.sent[0][1].chain
        assert [type(p).__name__ for p in first] == ["Plain", "Image"]
        assert first[0].text == "标题"
        assert first[1].file == "https://i/1.jpg"
        assert [type(p).__name__ for p in ctx.sent[1][1].chain] == ["Image"]
        assert ctx.sent[1][1].chain[0].file == "https://i/2.jpg"
        assert [type(p).__name__ for p in ctx.sent[2][1].chain] == ["Video"]
        assert all(umo == "aiocqhttp:GroupMessage:123" for umo, _ in ctx.sent)

    def test_qq_official_detected_by_adapter_id_without_platform_manager(self):
        ctx = SinkContext()
        official = TargetRef(adapter_id="qq_official", kind="group", target_id="abc")
        sink = AstrBotQqSink(ctx, max_media_per_batch=9)
        assert sink.media_per_message(official) == 1
        msg = RenderedMessage(
            text="hi",
            media=[Media(type="image", url="https://i/1.jpg"), Media(type="image", url="https://i/2.jpg")],
        )
        sink.send(official, msg)
        assert [len(c.chain) for _, c in ctx.sent] == [2, 1]
        assert ctx.sent[0][0] == "qq_official:GroupMessage:abc"

    def test_qq_official_full_type_is_treated_as_official(self):
        ctx = SinkContext()
        ctx.platform_manager = types.SimpleNamespace(
            get_insts=lambda: [types.SimpleNamespace(metadata={"id": "my_qq", "type": "qq_official_full", "name": ""})]
        )
        sink = AstrBotQqSink(ctx, max_media_per_batch=9)
        assert sink.media_per_message(TargetRef(adapter_id="my_qq", kind="group", target_id="1")) == 1

    def test_napcat_keeps_batch_limit(self):
        ctx = SinkContext()
        ctx.platform_manager = types.SimpleNamespace(
            get_insts=lambda: [types.SimpleNamespace(metadata={"id": "aiocqhttp", "type": "aiocqhttp", "name": "NapCat"})]
        )
        sink = AstrBotQqSink(ctx, max_media_per_batch=4)
        assert sink.media_per_message(GROUP) == 4

    def test_long_text_split_by_lines_and_media_attached_to_first(self):
        ctx = SinkContext()
        sink = AstrBotQqSink(ctx, max_text_per_message=10, max_media_per_batch=9)
        msg = RenderedMessage(
            text="第一行\n第二行\n第三行很长很长",
            media=[Media(type="image", url="https://i/1.jpg"), Media(type="image", url="https://i/2.jpg")],
        )
        sink.send(GROUP, msg)
        chains = [c.chain for _, c in ctx.sent]
        assert len(chains) == 2
        assert [type(p).__name__ for p in chains[0]] == ["Plain", "Image", "Image"]
        assert chains[0][0].text == "第一行\n第二行"
        assert [p.text for c in chains[1:] for p in c] == ["第三行很长很长"]
        rejoined = "\n".join([chains[0][0].text] + [p.text for c in chains[1:] for p in c])
        assert rejoined.replace("\n", "") == "第一行第二行第三行很长很长"

    def test_text_limit_follows_settings_and_safety_line(self):
        # 「每条 QQ 消息最多字数」每次现取（改设置立即生效），且永远不超过单条安全线 3500 字
        ctx = SinkContext()
        limit = {"n": 10}
        sink = AstrBotQqSink(ctx, max_text_per_message=lambda: limit["n"])
        assert len(sink.build_chains(RenderedMessage(text="字" * 25))) == 3
        limit["n"] = 5000
        assert sink._max_text_now() == 3500
        assert len(sink.build_chains(RenderedMessage(text="字" * 4000))) == 2
        limit["n"] = 0
        assert sink._max_text_now() == 3500

    def test_split_text_edges(self):
        assert split_text("", 10) == []
        assert split_text("short", 10) == ["short"]
        assert split_text("abcdefghijklmn", 5) == ["abcde", "fghij", "klmn"]
        assert split_text("a\nb\nc", 3) == ["a\nb", "c"]
        assert split_text("a\n\nb", 3) == ["a\n", "b"]
        assert split_text("a\nb", 0) == ["a\nb"]


# ============================================================
# 4. 端到端：假来源 → 规则 → 排版 → 队列 → 投递线程 → 假去向
# ============================================================


class Listener:
    """最小来源监听器：把消息交给流水线，状态与补拉回调记下来。"""

    def __init__(self, pipeline: Pipeline):
        self.pipeline = pipeline
        self.statuses = []
        self.reports = []

    def on_message(self, msg):
        self.pipeline.on_message(msg)

    def on_status(self, status):
        self.statuses.append(status)

    def on_recovered(self, report):
        self.reports.append(report)


class TestPipelineEndToEnd:
    def _build(self, queue, routes, sink=None, **kwargs):
        sink = sink or FakeSink()
        worker = DeliveryWorker(queue, sink, **kwargs)
        pipeline = Pipeline(queue, routes)
        return pipeline, worker, sink

    def test_fake_source_to_fake_sink(self, queue):
        routes = [
            make_route(
                rid="r1",
                name="阿明 → 群",
                match=Match(sources=[SourceRef(kind="private", id="u1")]),
                targets=[GROUP, GROUP2],
            )
        ]
        pipeline, worker, sink = self._build(queue, routes)
        source = FakeSource(Listener(pipeline))
        source.start()
        source.emit(make_msg(id="c1:m1", text="你好"))
        assert queue.counts()["pending"] == 2

        worker.start()
        try:
            assert wait_until(lambda: len(sink.sent) == 2)
        finally:
            worker.stop()
        assert [t for t, _ in sink.sent] == [GROUP, GROUP2]
        assert all(m.text == "[抖音] 阿明 · 14:32\n你好" for _, m in sink.sent)
        assert queue.counts() == {"pending": 0, "sending": 0, "failed": 0}
        assert worker.snapshot()["sent"] == 2

    def test_worker_started_first_receives_later_messages(self, queue):
        pipeline, worker, sink = self._build(queue, [make_route()], poll_interval=30.0)
        worker.start()
        try:
            pipeline.handle(make_msg(id="c1:m1", text="a"))
            worker.wake()
            assert wait_until(lambda: len(sink.sent) == 1)
            pipeline.handle(make_msg(id="c1:m2", text="b"))
            worker.wake()
            assert wait_until(lambda: len(sink.sent) == 2)
        finally:
            worker.stop()
        assert [m.text.splitlines()[-1] for _, m in sink.sent] == ["a", "b"]

    def test_recovered_messages_are_not_forwarded(self, queue):
        pipeline, worker, sink = self._build(queue, [make_route()])
        assert pipeline.handle(make_msg(id="c1:m1", recovered=True)) == []
        assert queue.counts()["pending"] == 0
        assert pipeline.handle(make_msg(id="c1:m2", recovered=False)) != []
        assert queue.counts()["pending"] == 1

    def test_no_route_or_disabled_route_enqueues_nothing(self, queue):
        pipeline, _, _ = self._build(queue, [make_route(enabled=False)])
        assert pipeline.handle(make_msg()) == []
        pipeline2 = Pipeline(queue, [])
        assert pipeline2.handle(make_msg()) == []
        assert queue.counts()["pending"] == 0

    def test_empty_content_is_skipped(self, queue):
        pipeline, _, _ = self._build(queue, [make_route()])
        empty = make_msg(kind="image", text="", title="", link="", media=[])
        assert pipeline.handle(empty) == []
        assert queue.counts()["pending"] == 0

    def test_same_target_hit_by_two_routes_enqueues_once(self, queue):
        routes = [
            make_route(rid="r1", targets=[GROUP]),
            make_route(rid="r2", match=Match(types=["text"]), targets=[GROUP, GROUP2]),
        ]
        pipeline, worker, sink = self._build(queue, routes)
        jobs = pipeline.handle(make_msg(id="c1:m1"))
        assert [(j.route_id, j.target.target_id) for j in jobs] == [("r1", "123"), ("r2", "456")]
        worker.run_once()
        worker.run_once()
        assert [t.target_id for t, _ in sink.sent] == ["123", "456"]

    def test_routes_and_max_length_can_be_hot_swapped(self, queue):
        # 长文字不截断（不丢内容）：最多字数只决定发送端拆成几条 QQ 消息，所以两条任务正文都完整保留
        current = {"routes": [make_route(targets=[GROUP])], "max_length": 1000}
        pipeline = Pipeline(queue, lambda: current["routes"], max_length=lambda: current["max_length"])
        pipeline.handle(make_msg(id="c1:m1", text="x" * 50))
        current["routes"] = [make_route(rid="r2", targets=[GROUP2])]
        current["max_length"] = 20
        pipeline.handle(make_msg(id="c1:m2", text="x" * 50))
        jobs = {j.message_id: j for j in queue.list()}
        assert jobs["c1:m1"].target == GROUP
        assert jobs["c1:m1"].route_id == "r1"
        assert jobs["c1:m2"].target == GROUP2
        assert jobs["c1:m2"].payload[0].text.endswith("x" * 50)
        assert pipeline._max_length_now() == 20

    def test_group_message_format_and_kinds(self, queue):
        routes = [make_route(targets=[GROUP])]
        pipeline, worker, sink = self._build(queue, routes)
        group_msg = make_msg(
            id="g:m1",
            kind="video_card",
            chat_kind="group",
            chat_id="g1",
            chat_name="福利群",
            sender_id="u2",
            sender_name="小红",
            title="好看的海",
            text="视频简介",
            link="https://www.douyin.com/video/7399",
            media=[Media(type="image", url="https://c/cover.jpg"), Media(type="video", url="https://v/play.mp4")],
        )
        pipeline.handle(group_msg)
        assert worker.run_once() is True
        assert len(sink.sent) == 1
        text = sink.sent[0][1].text
        assert text == "[抖音群] 福利群 · 小红 · 14:32\n好看的海\n视频简介\nhttps://www.douyin.com/video/7399"
        assert [m.type for m in sink.sent[0][1].media] == ["image", "video"]

    def test_failed_delivery_recorded_and_duplicate_blocked(self, queue):
        sink = FakeSink()
        sink.fail_times = 1
        pipeline, worker, _ = self._build(
            queue, [make_route()], sink=sink, settings={"retry_max_attempts": 1}
        )
        pipeline.handle(make_msg(id="c1:m1"))
        assert worker.run_once() is True
        assert queue.counts()["failed"] == 1
        assert pipeline.handle(make_msg(id="c1:m1")) == []  # 同一条消息不会再次入队
        assert queue.counts()["failed"] == 1

    def test_source_restart_resumes_pending_jobs(self, tmp_path):
        # 断电/重启场景：任务已落盘但没发出去，重启后接着发
        path = tmp_path / "state.db"
        s = Store(path)
        q = DeliveryQueue(s)
        Pipeline(q, [make_route()]).handle(make_msg(id="c1:m1"))
        s.close()

        s2 = Store(path)
        q2 = DeliveryQueue(s2)
        sink = FakeSink()
        worker = DeliveryWorker(q2, sink)
        worker.start()
        try:
            assert wait_until(lambda: len(sink.sent) == 1)
        finally:
            worker.stop()
        assert q2.counts() == {"pending": 0, "sending": 0, "failed": 0}
        s2.close()

"""投递线程：消费队列里的任务，调用 QQ 发送端发出去（失败重试、限速、死信、目标冷却）。

- 一个后台线程；同一目标严格按入队顺序逐条发送（不会乱序）；
- 限速：每个目标 + 全局两层令牌桶；被限流的目标先跳过，不挡其它目标；
- 目标冷却：某个目标连续发送失败时先暂停它一会儿（30 秒起、每次翻倍、最长 5 分钟），
  冷却期间不取它的任务，其它目标照常发；发送成功即恢复；
- 重试：可重试的失败按设置里的次数与间隔退避重试（next_at），重试用完或再试也没用的
  失败记为死信（failed），不再重发；
- 拆条续发：一条消息被拆成多条 QQ 消息时，中途失败只记下已发出去几条，重试从下一条
  接着发，不重发已经发出去的；
- 结果通过 on_result 回调通知（只在「最终有结果」时调用：发送成功 / 进死信），
  应用层用它写活动记录、发告警；目标从连续失败中恢复时另外回调 on_target_recovered；
- 发送端抛任何异常都只算这次失败，不能把投递线程带崩。
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from ..core import policy
from ..core.model import (
    FAILURE_NON_RETRYABLE,
    FAILURE_RETRYABLE,
    FAILURE_UNCERTAIN,
    DeliveryJob,
    TargetRef,
)
from .health import TargetHealth
from .ports import QqSink, SendError
from .queue import DeliveryQueue

logger = logging.getLogger("douyin_mover.delivery")

__all__ = ["DeliveryWorker"]

ResultCallback = Callable[[DeliveryJob, bool, str], None]
RecoveredCallback = Callable[[TargetRef, int], None]
SettingsSource = dict[str, Any] | Callable[[], dict[str, Any]] | None

_DEFAULT_MAX_ATTEMPTS = 4
_PRUNE_EVERY = 200


def error_text(exc: BaseException) -> str:
    """把异常转成给人看的一句话（空消息时至少给出异常类型）。"""
    text = str(exc).strip()
    if text:
        return text
    return "发送失败" if isinstance(exc, SendError) else type(exc).__name__


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, SendError):
        return bool(exc.retryable)
    return True


def _accepts_start(send: Callable[..., Any]) -> bool:
    """发送端是否接受 start 参数（拆条续发）；看不了签名就按不支持处理。"""
    try:
        return "start" in inspect.signature(send).parameters
    except (TypeError, ValueError):
        return False


class DeliveryWorker:
    """后台投递线程。start() 启动，stop() 停止；单测可直接调 run_once() 同步处理一条。"""

    def __init__(
        self,
        queue: DeliveryQueue,
        sink: QqSink,
        *,
        limiter: policy.RateLimiter | None = None,
        health: TargetHealth | None = None,
        settings: SettingsSource = None,
        on_result: ResultCallback | None = None,
        on_target_recovered: RecoveredCallback | None = None,
        poll_interval: float = 0.5,
        clock: Callable[[], float] = time.time,
    ):
        self._queue = queue
        self._sink = sink
        self._limiter = limiter
        self._health = health
        self._settings = settings
        self._on_result = on_result
        self._on_target_recovered = on_target_recovered
        self._poll_interval = max(0.01, float(poll_interval))
        self._clock = clock
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._sent = 0
        self._failed = 0
        self._retries = 0
        self._last_error = ""
        self._supports_start = _accepts_start(sink.send)
        self._prune_count = 0
        # 发送通道快照（按平台实例）：最近一次发送成功 / 失败的时间与原因
        self._channels: dict[str, dict[str, Any]] = {}
        self._last_tick = 0.0

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._wake.clear()
        self._thread = threading.Thread(target=self._run, name="douyin-mover-delivery", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        self._thread = None

    def wake(self) -> None:
        """有新任务入队时叫醒线程，不用等轮询间隔。"""
        self._wake.set()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            out: dict[str, Any] = {
                "running": self.running,
                "sent": self._sent,
                "failed": self._failed,
                "retries": self._retries,
                "last_error": self._last_error,
                "last_tick": self._last_tick,
                "channels": {k: dict(v) for k, v in self._channels.items()},
            }
        if self._health is not None:
            out["targets"] = self._health.snapshot()
        return out

    def _channel(self, adapter_id: str) -> dict[str, Any]:
        key = str(adapter_id or "")
        item = self._channels.get(key)
        if item is None:
            item = {"last_success_at": 0.0, "last_error": "", "last_error_at": 0.0, "sent": 0, "failed": 0}
            self._channels[key] = item
        return item

    def _settings_now(self) -> dict[str, Any]:
        value = self._settings() if callable(self._settings) else self._settings
        return value if isinstance(value, dict) else {}

    def _retry_plan(self, attempts_made: int) -> tuple[bool, float]:
        """失败 attempts_made 次后：还要不要重试、下次前等几秒。设置读不到时用默认（共 4 次尝试）。"""
        settings = self._settings_now()
        try:
            max_attempts = max(1, int(settings.get("retry_max_attempts", _DEFAULT_MAX_ATTEMPTS)))
        except (TypeError, ValueError):
            max_attempts = _DEFAULT_MAX_ATTEMPTS
        backoff = settings.get("retry_backoff_seconds")
        delays = list(backoff) if isinstance(backoff, list) else []
        if not policy.should_retry(attempts_made, max_attempts):
            return False, 0.0
        return True, policy.retry_delay(attempts_made, delays)

    def _send(self, job: DeliveryJob) -> None:
        """把任务里的内容发出去；第一条消息支持从上次发到的位置续发。"""
        start = max(0, int(getattr(job, "progress", 0) or 0))
        for index, message in enumerate(job.payload):
            begin = start if index == 0 else 0
            if begin and self._supports_start:
                self._sink.send(job.target, message, start=begin)
            else:
                self._sink.send(job.target, message)

    def run_once(self) -> bool:
        """处理一条到期任务；没有到期任务（或都被限流 / 冷却中）返回 False。"""
        now = self._clock()
        limiter = self._limiter
        health = self._health

        def allow(key: str) -> bool:
            if health is not None and not health.allows(key, now):
                return False
            return not (limiter is not None and limiter.wait_time(key, now) > 0.0)

        job = self._queue.claim_next(now, allow=allow)
        if job is None:
            return False
        key = policy.target_key(job.target)
        if limiter is not None:
            limiter.consume(key)
        try:
            self._send(job)
        except Exception as exc:
            err = error_text(exc)
            retryable = _is_retryable(exc)
            if retryable and health is not None:
                paused = health.record_failure(key, now, err)
                logger.warning("[douyin_mover] 目标 %s 发送失败，先暂停 %.0f 秒再试：%s", key, paused, err)
            retry, delay = self._retry_plan(job.attempts)
            if not retryable:
                retry, delay = False, 0.0
            if retry:
                progress = getattr(exc, "progress", None)
                updated = (
                    self._queue.mark_retry(job.id, err, next_at=now + delay, now=now, progress=progress) or job
                )
                with self._lock:
                    self._retries += 1
                    self._last_error = err
                    ch = self._channel(job.target.adapter_id)
                    ch["last_error"] = err
                    ch["last_error_at"] = now
                logger.warning(
                    "[douyin_mover] 发送失败，%.0f 秒后重试（第 %s 次）：%s",
                    delay,
                    updated.attempts,
                    err,
                )
                return True
            if not retryable:
                kind = FAILURE_NON_RETRYABLE
            elif getattr(exc, "uncertain", False):
                kind = FAILURE_UNCERTAIN
            else:
                kind = FAILURE_RETRYABLE
            failed = self._queue.mark_failed(job.id, err, now=now, failure_kind=kind) or job
            with self._lock:
                self._failed += 1
                self._last_error = err
                ch = self._channel(job.target.adapter_id)
                ch["last_error"] = err
                ch["last_error_at"] = now
                ch["failed"] = int(ch.get("failed", 0)) + 1
            self._notify(failed, False, err)
            return True
        self._queue.mark_done(job.id)
        previous_failures = health.record_success(key) if health is not None else 0
        with self._lock:
            self._sent += 1
            ch = self._channel(job.target.adapter_id)
            ch["last_success_at"] = now
            ch["sent"] = int(ch.get("sent", 0)) + 1
        self._notify(job, True, "")
        if previous_failures:
            self._notify_recovered(job.target, previous_failures)
        return True

    def _notify(self, job: DeliveryJob, ok: bool, error: str) -> None:
        callback = self._on_result
        if callback is None:
            return
        try:
            callback(job, ok, error)
        except Exception:
            logger.exception("[douyin_mover] 投递结果回调出错")

    def _notify_recovered(self, target: TargetRef, failures: int) -> None:
        callback = self._on_target_recovered
        if callback is None:
            return
        try:
            callback(target, failures)
        except Exception:
            logger.exception("[douyin_mover] 目标恢复回调出错")

    def _prune_limiter(self, now: float) -> None:
        limiter = self._limiter
        if limiter is None:
            return
        self._prune_count += 1
        if self._prune_count < _PRUNE_EVERY:
            return
        self._prune_count = 0
        try:
            limiter.prune_idle(now)
        except Exception:
            logger.exception("[douyin_mover] 清理限速桶出错")

    def _run(self) -> None:
        while not self._stop.is_set():
            self._last_tick = self._clock()
            try:
                worked = self.run_once()
            except Exception:
                logger.exception("[douyin_mover] 投递线程处理任务出错")
                worked = False
            if worked:
                self._prune_limiter(self._clock())
                continue
            delay = self._poll_interval
            try:
                due = self._queue.next_due(self._clock())
            except Exception:
                logger.exception("[douyin_mover] 读取下一条任务时间出错")
                due = None
            if due is not None:
                delay = max(0.01, min(delay, due))
            self._wake.wait(delay)
            self._wake.clear()

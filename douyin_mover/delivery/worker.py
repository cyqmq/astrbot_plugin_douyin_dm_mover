"""投递线程：消费队列里的任务，调用 QQ 发送端发出去（失败重试、限速、死信）。

- 一个后台线程；同一目标严格按入队顺序逐条发送（不会乱序）；
- 限速：每个目标 + 全局两层令牌桶；被限流的目标先跳过，不挡其它目标；
- 重试：可重试的失败按设置里的次数与间隔退避重试（next_at），重试用完或再试也没用的
  失败记为死信（failed），不再重发；
- 结果通过 on_result 回调通知（只在「最终有结果」时调用：发送成功 / 进死信），
  应用层用它写活动记录、发告警；
- 发送端抛任何异常都只算这次失败，不能把投递线程带崩。
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from ..core import policy
from ..core.model import DeliveryJob
from .ports import QqSink, SendError
from .queue import DeliveryQueue

logger = logging.getLogger("douyin_mover.delivery")

__all__ = ["DeliveryWorker"]

ResultCallback = Callable[[DeliveryJob, bool, str], None]
SettingsSource = dict[str, Any] | Callable[[], dict[str, Any]] | None

_DEFAULT_MAX_ATTEMPTS = 3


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


class DeliveryWorker:
    """后台投递线程。start() 启动，stop() 停止；单测可直接调 run_once() 同步处理一条。"""

    def __init__(
        self,
        queue: DeliveryQueue,
        sink: QqSink,
        *,
        limiter: policy.RateLimiter | None = None,
        settings: SettingsSource = None,
        on_result: ResultCallback | None = None,
        poll_interval: float = 0.5,
        clock: Callable[[], float] = time.time,
    ):
        self._queue = queue
        self._sink = sink
        self._limiter = limiter
        self._settings = settings
        self._on_result = on_result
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
            return {
                "running": self.running,
                "sent": self._sent,
                "failed": self._failed,
                "retries": self._retries,
                "last_error": self._last_error,
            }

    def _settings_now(self) -> dict[str, Any]:
        value = self._settings() if callable(self._settings) else self._settings
        return value if isinstance(value, dict) else {}

    def _retry_plan(self, attempts_made: int) -> tuple[bool, float]:
        """失败 attempts_made 次后：还要不要重试、下次前等几秒。设置读不到时用默认（3 次）。"""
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

    def run_once(self) -> bool:
        """处理一条到期任务；没有到期任务（或都被限流）返回 False。"""
        now = self._clock()
        limiter = self._limiter
        allow = None
        if limiter is not None:

            def allow(key: str) -> bool:
                return limiter.wait_time(key, now) <= 0.0

        job = self._queue.claim_next(now, allow=allow)
        if job is None:
            return False
        if limiter is not None:
            limiter.consume(policy.target_key(job.target))
        try:
            for message in job.payload:
                self._sink.send(job.target, message)
        except Exception as exc:
            err = error_text(exc)
            retry, delay = self._retry_plan(job.attempts)
            if not _is_retryable(exc):
                retry, delay = False, 0.0
            if retry:
                updated = self._queue.mark_retry(job.id, err, next_at=now + delay, now=now) or job
                with self._lock:
                    self._retries += 1
                    self._last_error = err
                logger.warning(
                    "[douyin_mover] 发送失败，%.0f 秒后重试（第 %s 次）：%s",
                    delay,
                    updated.attempts,
                    err,
                )
                return True
            failed = self._queue.mark_failed(job.id, err, now=now) or job
            with self._lock:
                self._failed += 1
                self._last_error = err
            self._notify(failed, False, err)
            return True
        self._queue.mark_done(job.id)
        with self._lock:
            self._sent += 1
        self._notify(job, True, "")
        return True

    def _notify(self, job: DeliveryJob, ok: bool, error: str) -> None:
        callback = self._on_result
        if callback is None:
            return
        try:
            callback(job, ok, error)
        except Exception:
            logger.exception("[douyin_mover] 投递结果回调出错")

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_once()
            except Exception:
                logger.exception("[douyin_mover] 投递线程处理任务出错")
                worked = False
            if worked:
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

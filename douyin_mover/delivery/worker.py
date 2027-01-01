"""投递线程：消费队列里的任务，调用 QQ 发送端发出去。

- 一个后台线程；按入队顺序逐条发送（同一个目标天然串行，不会乱序）；
- 发送成功：删除任务（已送达）；发送失败：标记失败并记下原因；
- 结果通过 on_result 回调通知（后续步骤用它写活动记录和告警）；
- 发送端抛任何异常都只算这次失败，不能把投递线程带崩。
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from ..core.model import DeliveryJob
from .ports import QqSink, SendError
from .queue import DeliveryQueue

logger = logging.getLogger("douyin_mover.delivery")

__all__ = ["DeliveryWorker"]

ResultCallback = Callable[[DeliveryJob, bool, str], None]


def error_text(exc: BaseException) -> str:
    """把异常转成给人看的一句话（空消息时至少给出异常类型）。"""
    text = str(exc).strip()
    if text:
        return text
    return "发送失败" if isinstance(exc, SendError) else type(exc).__name__


class DeliveryWorker:
    """后台投递线程。start() 启动，stop() 停止；单测可直接调 run_once() 同步处理一条。"""

    def __init__(
        self,
        queue: DeliveryQueue,
        sink: QqSink,
        *,
        on_result: ResultCallback | None = None,
        poll_interval: float = 0.5,
        clock: Callable[[], float] = time.time,
    ):
        self._queue = queue
        self._sink = sink
        self._on_result = on_result
        self._poll_interval = max(0.01, float(poll_interval))
        self._clock = clock
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._sent = 0
        self._failed = 0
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
                "last_error": self._last_error,
            }

    def run_once(self) -> bool:
        """处理一条到期任务；没有到期任务返回 False。"""
        job = self._queue.claim_next(self._clock())
        if job is None:
            return False
        try:
            for message in job.payload:
                self._sink.send(job.target, message)
        except Exception as exc:
            err = error_text(exc)
            self._queue.mark_failed(job.id, err, now=self._clock())
            with self._lock:
                self._failed += 1
                self._last_error = err
            self._notify(job, False, err)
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
            self._wake.wait(self._poll_interval)
            self._wake.clear()

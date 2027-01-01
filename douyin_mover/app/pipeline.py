"""消息流水线（应用层胶水）：收到抖音消息 → 规则命中 → 内置排版 → 入队。

- 补拉回来的历史消息不转发（只记录，由来源层处理）；
- 没有任何内容可发的消息（例如空图片）直接跳过；
- 同一条消息 × 同一个目标只入队一次（重复命中、重复投递都被队列挡掉）；
- 发送由投递线程（delivery.worker）完成，这里不碰网络、不阻塞。

规则与设置支持传函数（每次现取），这样改完规则 / 设置不用重建流水线就能生效。
"""

from __future__ import annotations

from collections.abc import Callable

from ..core import format as fmt
from ..core import policy, router
from ..core.model import DeliveryJob, IncomingMessage, Route
from ..delivery.queue import DeliveryQueue

__all__ = ["Pipeline"]

DEFAULT_MAX_LENGTH = 1000


class Pipeline:
    """一条消息 → 若干条投递任务。"""

    def __init__(
        self,
        queue: DeliveryQueue,
        routes: list[Route] | Callable[[], list[Route]],
        *,
        max_length: int | Callable[[], int] = DEFAULT_MAX_LENGTH,
    ):
        self._queue = queue
        self._routes = routes
        self._max_length = max_length

    def _routes_now(self) -> list[Route]:
        value = self._routes() if callable(self._routes) else self._routes
        return list(value or [])

    def _max_length_now(self) -> int:
        value = self._max_length() if callable(self._max_length) else self._max_length
        try:
            return int(value)
        except (TypeError, ValueError):
            return DEFAULT_MAX_LENGTH

    def handle(self, msg: IncomingMessage) -> list[DeliveryJob]:
        """处理一条消息，返回本次新入队的任务（已过滤 / 无命中 / 重复时为空列表）。"""
        if not policy.is_forwardable(msg):
            return []
        rendered = fmt.format_message(msg, max_length=self._max_length_now())
        if rendered is None:
            return []
        jobs: list[DeliveryJob] = []
        for hit in router.resolve(msg, self._routes_now()):
            job = self._queue.enqueue(msg.id, hit.route.id, hit.target, [rendered])
            if job is not None:
                jobs.append(job)
        return jobs

    def on_message(self, msg: IncomingMessage) -> None:
        """来源监听器回调入口（来源适配器的 on_message 直接绑到这里）。"""
        self.handle(msg)

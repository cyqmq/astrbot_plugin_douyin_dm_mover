"""QQ 去向端口：投递层只依赖这里的接口，不直接依赖 AstrBot 适配器。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..core.model import RenderedMessage, TargetRef


class SendError(Exception):
    """发送失败。

    retryable=False 表示再试也没用（目标不存在、没权限、平台未加载等），
    投递层直接记为失败并告警，不浪费重试次数。
    """

    def __init__(
        self,
        message: str = "",
        retryable: bool = True,
        progress: int | None = None,
        uncertain: bool = False,
    ):
        super().__init__(message)
        self.retryable = retryable
        # 一条消息拆成多条 QQ 消息发时：失败前已经成功发出几条（None = 不知道 / 没发出去）
        self.progress = progress
        # 不确定是否已经送达（例如请求超时）：可以手动重试，重试时复用同一个幂等键
        self.uncertain = bool(uncertain)


@dataclass(frozen=True)
class PlatformInfo:
    id: str  # AstrBot 平台实例 id（如 aiocqhttp）
    name: str  # 显示名（如 NapCat）
    type: str  # 平台类型（aiocqhttp / qq_official / ...）


@runtime_checkable
class QqSink(Protocol):
    """QQ 发送端：把一条渲染好的消息发到指定目标。"""

    def send(self, target: TargetRef, message: RenderedMessage, *, start: int = 0) -> None: ...

    def platforms(self) -> list[PlatformInfo]: ...

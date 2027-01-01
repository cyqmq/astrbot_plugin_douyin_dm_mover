"""应用层端口：告警走 AstrBot 现有通知方式，不自己实现发送通道。"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class Notifier(Protocol):
    """告警通知：实现方用 AstrBot 的 context.send_message 发到配置的会话。"""

    def notify(self, text: str) -> bool: ...

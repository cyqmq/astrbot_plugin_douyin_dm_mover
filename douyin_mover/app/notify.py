"""告警：走 AstrBot 现有通知方式 `context.send_message(告警会话, MessageChain)`，不自己实现发送通道。

- 告警会话来自设置里的 `alert_target`（AstrBot 会话标识，留空 = 不发告警）；
- 支持传函数（每次现取），改完设置立即生效；
- 发送失败只记日志、返回 False，绝不抛异常影响搬运。
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from ..core.model import DeliveryJob, SourceStatus, TargetRef
from ..delivery.sender import run_awaitable

logger = logging.getLogger("douyin_mover.notify")

__all__ = [
    "AstrBotNotifier",
    "dead_letter_text",
    "needs_login_text",
    "recovery_text",
    "target_text",
]

_TARGET_KIND_TEXT = {"group": "群聊", "private": "私聊"}


def target_text(target: TargetRef, platform_name: str = "") -> str:
    """目标 → 给人看的文字（例如「NapCat · 群聊 · 123」）。"""
    kind = _TARGET_KIND_TEXT.get(target.kind, target.kind or "会话")
    platform = str(platform_name or target.adapter_id or "").strip()
    return f"{platform} · {kind} · {target.target_id}"


def dead_letter_text(job: DeliveryJob, error: str, *, platform_name: str = "") -> str:
    """消息最终没发出去（死信）时的告警文字。"""
    reason = str(error or "").strip() or "未知原因"
    attempts = max(1, int(job.attempts or 1))
    return (
        "「抖音消息搬运」有消息没发出去\n"
        f"发给：{target_text(job.target, platform_name)}\n"
        f"原因：{reason}\n"
        f"已尝试 {attempts} 次，不再重试。可在控制台「记录」里查看。"
    )


def recovery_text(target: TargetRef, failures: int, *, platform_name: str = "") -> str:
    """之前连续发送失败的目标恢复正常的告警文字。"""
    who = target_text(target, platform_name)
    times = max(1, int(failures or 1))
    return (
        "「抖音消息搬运」发送已恢复正常\n"
        f"目标：{who}\n"
        f"之前连续失败 {times} 次，现在可以正常送达，之前排队的消息会继续发出。"
    )


def needs_login_text(status: SourceStatus) -> str:
    """抖音登录失效时的告警文字。"""
    nickname = str(status.nickname or "").strip()
    who = f"抖音账号「{nickname}」" if nickname else "抖音账号"
    reason = str(status.last_error or "").strip()
    tail = f"（{reason}）" if reason else ""
    return f"「抖音消息搬运」{who}登录已失效{tail}，请打开控制台重新扫码登录。"


class AstrBotNotifier:
    """实现 Notifier：把告警文字发到设置里的告警会话。"""

    def __init__(
        self,
        context: Any,
        target: str | Callable[[], str] = "",
        *,
        submit: Callable[[Awaitable[Any]], Any] | None = None,
    ):
        self._context = context
        self._target = target
        self._submit = submit

    def target(self) -> str:
        value = self._target() if callable(self._target) else self._target
        return str(value or "").strip()

    def notify(self, text: str) -> bool:
        """发一条告警；没配告警会话、平台找不到或发送失败都返回 False（不抛异常）。"""
        target = self.target()
        message = str(text or "").strip()
        if not target or not message:
            return False
        from astrbot.api.event import MessageChain
        from astrbot.api.message_components import Plain

        try:
            coro = self._context.send_message(target, MessageChain([Plain(message)]))
            result = run_awaitable(coro, self._submit)
        except Exception as exc:
            logger.warning("[douyin_mover] 发送告警失败：%s", exc)
            return False
        if result is False:
            logger.warning("[douyin_mover] 发送告警失败：找不到告警会话「%s」对应的平台", target)
            return False
        return True

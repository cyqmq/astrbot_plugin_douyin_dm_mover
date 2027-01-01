"""目标健康状态：某个 QQ 目标连续发送失败时，先暂停它一会儿再试。

参考（Steam 状态监控 PR #68「故障会话退避」、NapCat 监控「连续失败阈值 + 冷却」）：
- 一次可重试的失败后，这个目标进入冷却（30 秒），连续失败每次翻倍，最长 5 分钟；
- 冷却期间跳过这个目标（不取它的任务、不发送），其它目标不受影响；
- 发送成功后清零并恢复正常；
- 只存在内存里（重启即清零）：重启后先试着发，失败了再冷却即可，不需要持久化。

只给「可重试的失败」用；「再试也没用」的失败（平台没加载、没权限等）不进冷却，
让每条消息各自快速记失败，用户能一眼看到所有受影响的消息。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

__all__ = ["DEFAULT_BACKOFF", "TargetHealth"]

DEFAULT_BACKOFF = (30.0, 60.0, 120.0, 240.0, 300.0)


@dataclass
class _TargetState:
    failures: int = 0
    cooldown_until: float = 0.0
    last_error: str = ""


class TargetHealth:
    """每个目标连续失败次数与冷却时间（线程安全）。"""

    def __init__(self, backoff: tuple[float, ...] | list[float] = DEFAULT_BACKOFF):
        steps = [max(0.0, float(x)) for x in backoff if float(x) >= 0]
        self._backoff = tuple(steps) or DEFAULT_BACKOFF
        self._states: dict[str, _TargetState] = {}
        self._lock = threading.Lock()

    @property
    def backoff(self) -> tuple[float, ...]:
        return self._backoff

    def allows(self, key: str, now: float) -> bool:
        """这个目标现在能不能发（不在冷却中）。"""
        with self._lock:
            state = self._states.get(key)
            return state is None or float(now) >= state.cooldown_until

    def cooldown_left(self, key: str, now: float) -> float:
        """还要冷却多少秒（0 = 没在冷却）。"""
        with self._lock:
            state = self._states.get(key)
            if state is None:
                return 0.0
            return max(0.0, state.cooldown_until - float(now))

    def record_failure(self, key: str, now: float, error: str = "") -> float:
        """记一次可重试的失败，返回这次冷却多少秒。"""
        with self._lock:
            state = self._states.get(key)
            if state is None:
                state = _TargetState()
                self._states[key] = state
            state.failures += 1
            idx = min(state.failures - 1, len(self._backoff) - 1)
            delay = self._backoff[idx]
            state.cooldown_until = max(state.cooldown_until, float(now) + delay)
            if error:
                state.last_error = str(error)
            return delay

    def record_success(self, key: str) -> int:
        """发送成功：清零。返回之前连续失败了几次（0 = 之前就是正常的，用于判断要不要报恢复）。"""
        with self._lock:
            state = self._states.pop(key, None)
            return int(state.failures) if state is not None else 0

    def failures(self, key: str) -> int:
        with self._lock:
            state = self._states.get(key)
            return int(state.failures) if state is not None else 0

    def snapshot(self) -> dict[str, Any]:
        """给状态接口看：正在冷却的目标与连续失败次数。"""
        with self._lock:
            return {
                key: {"failures": state.failures, "cooldown_until": state.cooldown_until, "last_error": state.last_error}
                for key, state in self._states.items()
                if state.failures > 0
            }

"""告警闸门：同一类问题短时间内只提醒一次，避免告警刷屏。

参考（模型状态检测的「按提供器冷却 + 全局冷却 + 冷却时间落盘」、NapCat 监控的
「只有发送成功才记冷却、同类告警正在发送不重复发」）：
- 冷却时间存在 state.db 的杂项键里（`alert.cd.<类别>`），重启不会重新刷一遍告警；
- 只有提醒真的发出去（notifier.notify 返回 True）才记冷却：没发出去的，下一条失败还会再试；
- 同一类告警正在发送时，并发的第二次直接跳过；
- 问题恢复后调用 clear() 清掉冷却，下次再出问题马上能提醒；
- bypass=True 用于「已恢复」这类必须送达的提醒：不受冷却限制，也不重新开始冷却。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from ..store import Store

__all__ = ["DEFAULT_ALERT_COOLDOWN", "AlertGate"]

DEFAULT_ALERT_COOLDOWN = 300.0  # 同一类告警默认 5 分钟内只提醒一次


class AlertGate:
    """带冷却的告警发送（冷却落盘，发送成功才记账）。"""

    def __init__(
        self,
        store: Store,
        notifier: Any,
        *,
        cooldown_seconds: float = DEFAULT_ALERT_COOLDOWN,
        clock: Callable[[], float] = time.time,
    ):
        self._store = store
        self._notifier = notifier
        self._cooldown = max(0.0, float(cooldown_seconds))
        self._clock = clock
        self._lock = threading.Lock()
        self._in_flight: set[str] = set()

    @property
    def cooldown_seconds(self) -> float:
        return self._cooldown

    def _kv_key(self, key: str) -> str:
        return f"alert.cd.{key}"

    def cooling(self, key: str, now: float | None = None) -> bool:
        """这一类告警是否还在冷却期内（只看不记）。"""
        if self._cooldown <= 0:
            return False
        when = float(self._clock() if now is None else now)
        raw = self._store.get_kv(self._kv_key(key))
        if not raw:
            return False
        try:
            last = float(raw)
        except (TypeError, ValueError):
            return False
        return when - last < self._cooldown

    def mark_sent(self, key: str, now: float | None = None) -> None:
        """记下这一类告警刚发出去的时间（开始冷却）。"""
        when = float(self._clock() if now is None else now)
        self._store.set_kv(self._kv_key(key), str(when))

    def clear(self, key: str) -> None:
        """问题恢复了：清掉冷却，下次再出问题马上能提醒。"""
        self._store.execute("DELETE FROM kv WHERE key = ?", (self._kv_key(key),))

    def send(self, key: str, text: str, *, bypass: bool = False) -> bool:
        """发一条告警；冷却中 / 正在发送 / 没配通知通道 / 发送失败都返回 False。"""
        key = str(key or "default")
        with self._lock:
            if not bypass and self.cooling(key):
                return False
            if key in self._in_flight:
                return False
            self._in_flight.add(key)
        ok = False
        try:
            result = self._notifier.notify(text)
            ok = bool(result)
            if ok and not bypass:
                self.mark_sent(key)
            return ok
        finally:
            with self._lock:
                self._in_flight.discard(key)

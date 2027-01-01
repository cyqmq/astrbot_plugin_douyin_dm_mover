"""去重窗口：同一个消息 id 在窗口内只处理一次（存在 state.db 的 sent_keys 表，重启不丢）。

- 键 = 消息 id（`policy.dedupe_key`，会话 id + 原始消息 id）；
- 补拉回来的历史消息也记进去重键，避免之后实时推送同一条消息时被再转发一次；
- 窗口 = 设置里的 `dedupe_window_seconds`；0 表示不去重；
- 过期的键用 prune() 清掉，表不会无限变大。
"""

from __future__ import annotations

import time
from collections.abc import Callable

from ..store import Store

__all__ = ["DedupeWindow"]


class DedupeWindow:
    """按时间窗口的持久化去重。"""

    def __init__(
        self,
        store: Store,
        window_seconds: float | Callable[[], float] = 0,
        *,
        clock: Callable[[], float] = time.time,
    ):
        self._store = store
        self._window = window_seconds
        self._clock = clock

    def window(self) -> float:
        """当前生效的窗口秒数（支持传函数：改设置后立即生效）。"""
        value = self._window() if callable(self._window) else self._window
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            return 0.0

    def check_and_remember(self, key: str, now: float | None = None) -> bool:
        """窗口内第一次出现返回 True 并记住；窗口内重复出现返回 False。

        窗口为 0（关闭去重）时永远返回 True，也不写表。
        """
        window = self.window()
        if window <= 0:
            return True
        key = str(key or "")
        if not key:
            return True
        now = float(self._clock() if now is None else now)
        cutoff = now - window
        with self._store.transaction() as conn:
            row = conn.execute("SELECT ts FROM sent_keys WHERE key = ?", (key,)).fetchone()
            if row is not None and float(row["ts"]) > cutoff:
                return False
            conn.execute(
                "INSERT INTO sent_keys (key, ts) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET ts = excluded.ts",
                (key, now),
            )
        return True

    def seen(self, key: str, now: float | None = None) -> bool:
        """这个键在窗口内是否已经出现过（只看不记）。"""
        window = self.window()
        if window <= 0:
            return False
        now = float(self._clock() if now is None else now)
        rows = self._store.query("SELECT ts FROM sent_keys WHERE key = ?", (str(key),))
        return bool(rows) and float(rows[0]["ts"]) > now - window

    def prune(self, now: float | None = None) -> int:
        """删掉已过期的键，返回删了几条；去重关闭时不删（返回 0）。"""
        window = self.window()
        if window <= 0:
            return 0
        now = float(self._clock() if now is None else now)
        return self._store.execute("DELETE FROM sent_keys WHERE ts <= ?", (now - window,))

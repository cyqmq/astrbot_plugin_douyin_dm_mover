"""运行日志环形缓冲：给控制台「日志」接口用（不落盘，只保留最近 500 条）。

- 挂在 `douyin_mover` 日志器上，记录插件自己的运行日志（不抓 AstrBot 其它日志）；
- 只存内存：重启后清空（要长期保留看 AstrBot 自己的日志文件）；
- 按级别（该级别及以上）与关键词（不区分大小写）筛选，新的在前；
- 日志级别跟随设置里的 `log_level` 热改。
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from typing import Any

__all__ = ["MAX_LOG_LINES", "LogRing"]

MAX_LOG_LINES = 500
_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


class LogRing(logging.Handler):
    """把 douyin_mover 的日志收进内存环形缓冲。"""

    def __init__(self, capacity: int = MAX_LOG_LINES, *, logger_name: str = "douyin_mover"):
        super().__init__(level=logging.NOTSET)
        self._capacity = max(1, int(capacity))
        self._records: deque[dict[str, Any]] = deque(maxlen=self._capacity)
        self._lock = threading.Lock()
        self._logger_name = logger_name
        self._logger: logging.Logger | None = None
        self.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            item = {
                "ts": float(record.created),
                "level": str(record.levelname or "INFO"),
                "msg": str(msg),
            }
        except Exception:  # noqa: BLE001 - 日志处理器不能反过来把程序带崩
            return
        with self._lock:
            self._records.append(item)

    # ------------------------------------------------------------------
    # 挂载 / 卸载 / 级别
    # ------------------------------------------------------------------
    def attach(self) -> None:
        lg = logging.getLogger(self._logger_name)
        with self._lock:
            if self not in lg.handlers:
                lg.addHandler(self)
            self._logger = lg

    def detach(self) -> None:
        lg = logging.getLogger(self._logger_name)
        with self._lock:
            if self in lg.handlers:
                lg.removeHandler(self)
            self._logger = None

    def set_level(self, level: str) -> None:
        """设置插件日志级别（同时影响 AstrBot 日志文件里的这部分日志）。"""
        name = str(level or "INFO").upper()
        value = _LEVELS.get(name, logging.INFO)
        lg = logging.getLogger(self._logger_name)
        lg.setLevel(value)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def snapshot(self, *, level: str | None = None, q: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        """最近日志（新的在前）：level = 该级别及以上（ALL / 空 = 全部），q = 关键词。"""
        try:
            size = max(1, min(int(limit or 200), MAX_LOG_LINES))
        except (TypeError, ValueError):
            size = 200
        want = str(level or "").strip().upper()
        min_level = _LEVELS.get(want) if want and want != "ALL" else None
        keyword = str(q or "").strip().lower()
        with self._lock:
            items = list(self._records)
        out: list[dict[str, Any]] = []
        for item in reversed(items):
            if min_level is not None and _LEVELS.get(str(item.get("level") or ""), 0) < min_level:
                continue
            if keyword and keyword not in str(item.get("msg") or "").lower():
                continue
            out.append(dict(item))
            if len(out) >= size:
                break
        return out

    def clear(self) -> None:
        with self._lock:
            self._records.clear()

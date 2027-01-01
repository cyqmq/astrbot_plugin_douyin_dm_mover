"""活动记录：最近搬了什么 / 哪条失败及原因 / 补回情况 / 状态变化。

- 存在 state.db 的 activity 表里，重启不丢；环形保留最近 500 条（旧的自动清掉）；
- 每次记录同时累加计数（收到 / 已转发 / 失败 / 补回），供状态接口展示；
- 面向用户的文字全部是普通中文，界面直接显示即可。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from ..core.model import (
    ACTIVITY_KIND_TEXT,
    ACTIVITY_KINDS,
    ActivityEvent,
    RecoveryReport,
)
from ..store import Store

__all__ = [
    "COUNTER_KINDS",
    "ActivityLog",
    "event_to_dict",
    "kind_text",
    "recovery_detail",
]

MAX_EVENTS = 500
COUNTER_KINDS = ("received", "forwarded", "failed", "recovered")


def kind_text(kind: str) -> str:
    return ACTIVITY_KIND_TEXT.get(kind, "其他")


def event_to_dict(event: ActivityEvent) -> dict[str, Any]:
    """活动事件 → 接口返回的字典（字段与 API 契约一致）。"""
    return {
        "ts": event.ts,
        "kind": event.kind,
        "kind_text": kind_text(event.kind),
        "ok": bool(event.ok),
        "summary": event.summary,
        "detail": dict(event.detail),
    }


def recovery_detail(report: RecoveryReport) -> dict[str, Any]:
    """补拉报告 → 活动事件 detail（字段与 API 契约一致）。"""
    return {
        "reason": report.reason,
        "reason_text": report.reason_text(),
        "gap_seconds": report.gap_seconds,
        "conversations": report.conversations,
        "recovered": report.recovered,
        "ok": report.ok,
        "note": report.note,
        "conversations_detail": [dict(d) for d in report.conversations_detail],
    }


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class ActivityLog:
    """活动记录的读写（SQLite）。"""

    def __init__(self, store: Store, *, limit: int = MAX_EVENTS, clock: Callable[[], float] = time.time):
        self._store = store
        self._limit = max(1, int(limit))
        self._clock = clock

    @property
    def limit(self) -> int:
        return self._limit

    def record(
        self,
        kind: str,
        ok: bool,
        summary: str,
        detail: dict[str, Any] | None = None,
        *,
        ts: float | None = None,
        count: int = 1,
    ) -> ActivityEvent:
        """记一条活动，并把对应计数加上 count（只有计数器里的类型才加）。"""
        if kind not in ACTIVITY_KINDS:
            kind = "state"
        when = float(self._clock() if ts is None else ts)
        data = dict(detail or {})
        summary_text = str(summary or "")
        with self._store.transaction() as conn:
            conn.execute(
                "INSERT INTO activity (ts, kind, ok, summary, detail_json) VALUES (?, ?, ?, ?, ?)",
                (when, kind, int(bool(ok)), summary_text, json.dumps(data, ensure_ascii=False)),
            )
            conn.execute(
                "DELETE FROM activity WHERE id NOT IN "
                "(SELECT id FROM activity ORDER BY id DESC LIMIT ?)",
                (self._limit,),
            )
            if kind in COUNTER_KINDS and count:
                self._add_counter(conn, kind, count)
        return ActivityEvent(ts=when, kind=kind, ok=bool(ok), summary=summary_text, detail=data)

    def add_counter(self, name: str, count: int = 1) -> int:
        """单独累加一个计数（比如去重跳过的条数），返回累加后的值。"""
        with self._store.transaction() as conn:
            return self._add_counter(conn, str(name), int(count))

    def _add_counter(self, conn: Any, name: str, count: int) -> int:
        key = f"counter.{name}"
        row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        value = (_to_int(row["value"]) if row is not None else 0) + int(count)
        conn.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        return value

    def counter(self, name: str) -> int:
        return _to_int(self._store.get_kv(f"counter.{name}", "0"))

    def counters(self) -> dict[str, int]:
        """状态接口用的累计计数：收到 / 已转发 / 失败 / 补回。"""
        return {name: self.counter(name) for name in COUNTER_KINDS}

    def list(
        self,
        *,
        kind: str | None = None,
        ok: bool | None = None,
        q: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """按时间倒序查活动（可按类型、成败、关键词过滤），返回接口字典列表。"""
        size = max(1, min(int(limit), self._limit))
        where: list[str] = []
        params: list[Any] = []
        if kind:
            where.append("kind = ?")
            params.append(str(kind))
        if ok is not None:
            where.append("ok = ?")
            params.append(int(bool(ok)))
        keyword = str(q or "").strip()
        if keyword:
            where.append("summary LIKE ? ESCAPE '\\'")
            params.append(f"%{_like_escape(keyword)}%")
        sql = "SELECT ts, kind, ok, summary, detail_json FROM activity"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(size)
        out: list[dict[str, Any]] = []
        for row in self._store.query(sql, tuple(params)):
            try:
                detail = json.loads(row["detail_json"]) if row["detail_json"] else {}
            except ValueError:
                detail = {}
            out.append(
                event_to_dict(
                    ActivityEvent(
                        ts=float(row["ts"]),
                        kind=str(row["kind"]),
                        ok=bool(row["ok"]),
                        summary=str(row["summary"]),
                        detail=detail if isinstance(detail, dict) else {},
                    )
                )
            )
        return out

    def count(self) -> int:
        rows = self._store.query("SELECT COUNT(*) AS n FROM activity")
        return int(rows[0]["n"]) if rows else 0

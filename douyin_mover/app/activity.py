"""活动记录与计数：最近搬了什么 / 哪条失败及原因 / 补回情况 / 状态变化 / 跳过。

- 活动记录存在 state.db 的 activity 表里，重启不丢；环形保留最近 500 条（旧的自动清掉）；
- 计数同时写两份：kv 里的累计值（总计）和 metrics_daily 里的按天值（「今日」按服务器本地日期 0 点重置）；
- 时间戳统一存 UTC 秒（float），「今日」由服务器本地日期派生；
- 口径（与接口文档一致）：
    received  实时入站消息数（不含断线补回，含被去重/未命中跳过的）
    forwarded 消息级：所有目标都发送成功
    partial   消息级：部分目标成功、部分目标失败
    failed    消息级：所有目标都失败（忽略仍计入失败）
    media_failed 消息级：媒体下载失败、没能发送（单列，不算在 failed 里）
    recovered 断线补回的消息数（只记录不转发）
    skipped_* 跳过的消息：no_rule（没有规则命中）/ duplicate（去重）/ empty（没有可发送的内容）
- 面向用户的文字全部是普通中文，界面直接显示即可。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from ..core.model import (
    ACTIVITY_KIND_TEXT,
    ACTIVITY_KINDS,
    ActivityEvent,
    RecoveryReport,
)
from ..store import Store

__all__ = [
    "AUTO_COUNTER_KINDS",
    "COUNTER_KINDS",
    "ActivityLog",
    "day_key",
    "event_to_dict",
    "kind_text",
    "recovery_detail",
]

MAX_EVENTS = 500
# 旧接口的累计计数（今日/总计拆分见 metrics）
COUNTER_KINDS = ("received", "forwarded", "failed", "recovered")
# 记录活动时自动加一的计数：全部计数都由调用方按口径显式累加（消息级结果不会因多个目标重复计数）
AUTO_COUNTER_KINDS: tuple[str, ...] = ()


def kind_text(kind: str) -> str:
    return ACTIVITY_KIND_TEXT.get(kind, "其他")


def day_key(ts: float) -> str:
    """时间戳 → 服务器本地日期（YYYY-MM-DD），用于「今日」聚合。"""
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d")
    except (OSError, OverflowError, ValueError):
        return datetime.now().strftime("%Y-%m-%d")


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
    """活动记录与计数（SQLite）。"""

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
        """记一条活动；收到 / 补回自动计数，其余计数由调用方按口径显式累加。"""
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
            if kind in AUTO_COUNTER_KINDS and count:
                self._add_counter(conn, kind, count, when)
        return ActivityEvent(ts=when, kind=kind, ok=bool(ok), summary=summary_text, detail=data)

    def add_counter(self, name: str, count: int = 1, *, ts: float | None = None) -> int:
        """累加一个计数（总计 + 当天），返回累加后的总计值。count 可以为负（重试成功后修正结果）。"""
        when = float(self._clock() if ts is None else ts)
        with self._store.transaction() as conn:
            return self._add_counter(conn, str(name), int(count), when)

    def _add_counter(self, conn: Any, name: str, count: int, ts: float) -> int:
        key = f"counter.{name}"
        row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        value = (_to_int(row["value"]) if row is not None else 0) + int(count)
        conn.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        day = day_key(ts)
        conn.execute(
            "INSERT INTO metrics_daily (day, name, value) VALUES (?, ?, ?) "
            "ON CONFLICT(day, name) DO UPDATE SET value = metrics_daily.value + excluded.value",
            (day, str(name), int(count)),
        )
        return value

    def counter(self, name: str) -> int:
        return _to_int(self._store.get_kv(f"counter.{name}", "0"))

    def today(self, name: str, *, day: str | None = None) -> int:
        """某个计数在指定本地日期（默认今天）的值。"""
        key = day or day_key(self._clock())
        rows = self._store.query("SELECT value FROM metrics_daily WHERE day = ? AND name = ?", (key, str(name)))
        return _to_int(rows[0]["value"]) if rows else 0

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

    def kind_counts(self) -> dict[str, int]:
        """各类型活动记录条数（整张表，不受筛选和条数上限影响）；每条记录只属于一个类型，合计 = count()。"""
        rows = self._store.query("SELECT kind, COUNT(*) AS n FROM activity GROUP BY kind")
        return {str(r["kind"]): int(r["n"]) for r in rows}

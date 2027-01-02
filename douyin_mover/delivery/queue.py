"""投递队列：持久化在 state.db 的 jobs 表里（入队即落盘，重启不丢）。

- 入队即落盘：断电 / 重启后还没发完的任务还在；
- 同一条消息 × 同一个目标只保留一个任务（重复投递、重复命中、失败后再入队都被挡掉）；
- 取任务即标记「发送中」并记一次尝试；启动时把上次卡在「发送中」的任务放回待发
  （至少一次投递：宁可重发，不丢）；
- 发送成功后删除任务（已送达）；还能重试的失败放回待发并定好下次时间（next_at），
  重试用完或再试也没用的失败记为 failed（死信，保留原因，不再重发）；
- 取出任务时可传 allow(target_key)：被限流的目标先跳过，不挡其它目标的消息，
  同一目标内部仍严格按入队顺序。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from typing import Any

from ..core import policy
from ..core.model import DeliveryJob, RenderedMessage, TargetRef, new_id
from ..store import Store

__all__ = ["DeliveryQueue"]


def _target_to_json(target: TargetRef) -> str:
    return json.dumps(
        {"adapter_id": target.adapter_id, "kind": target.kind, "target_id": target.target_id},
        ensure_ascii=False,
    )


def _target_from_json(raw: Any) -> TargetRef:
    try:
        data = json.loads(raw) if isinstance(raw, str) else {}
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    return TargetRef(
        adapter_id=str(data.get("adapter_id") or ""),
        kind=str(data.get("kind") or ""),
        target_id=str(data.get("target_id") or ""),
    )


def _payload_to_json(payload: list[RenderedMessage]) -> str:
    return json.dumps([m.to_dict() for m in payload], ensure_ascii=False)


def _payload_from_json(raw: Any) -> list[RenderedMessage]:
    try:
        data = json.loads(raw) if isinstance(raw, str) else []
    except ValueError:
        data = []
    return [RenderedMessage.from_dict(item) for item in data] if isinstance(data, list) else []


def _row_to_job(row: Mapping[str, Any]) -> DeliveryJob:
    keys = set(row.keys()) if hasattr(row, "keys") else set()

    def opt(name: str, default: Any) -> Any:
        if name in keys and row[name] is not None:
            return row[name]
        return default

    return DeliveryJob(
        id=str(row["id"]),
        message_id=str(row["message_id"]),
        route_id=str(row["route_id"]),
        target=_target_from_json(row["target_json"]),
        payload=_payload_from_json(row["payload_json"]),
        status=str(row["status"]),
        attempts=int(row["attempts"]),
        next_at=float(row["next_at"]),
        last_error=str(row["last_error"]),
        created_at=float(row["created_at"]),
        progress=int(opt("progress", 0)),
        ignored=bool(opt("ignored", 0)),
        ignored_at=float(opt("ignored_at", 0.0)),
        failure_kind=str(opt("failure_kind", "") or ""),
    )


class DeliveryQueue:
    """待发任务的持久化队列。"""

    def __init__(self, store: Store, *, clock: Callable[[], float] = time.time):
        self._store = store
        self._clock = clock

    @property
    def store(self) -> Store:
        return self._store

    def enqueue(
        self,
        message_id: str,
        route_id: str,
        target: TargetRef,
        payload: list[RenderedMessage],
    ) -> DeliveryJob | None:
        """新任务入队；同一条消息 × 同一个目标已有任务（待发 / 发送中 / 失败）时返回 None。"""
        if not str(message_id or "").strip() or not payload:
            return None
        key = policy.target_key(target)
        now = float(self._clock())
        job = DeliveryJob(
            id=new_id("job"),
            message_id=str(message_id),
            route_id=str(route_id or ""),
            target=target,
            payload=list(payload),
            status="pending",
            attempts=0,
            next_at=now,
            created_at=now,
        )
        with self._store.transaction() as conn:
            dup = conn.execute(
                "SELECT 1 FROM jobs WHERE message_id = ? AND target_key = ? LIMIT 1",
                (job.message_id, key),
            ).fetchone()
            if dup is not None:
                return None
            conn.execute(
                "INSERT INTO jobs (id, message_id, route_id, target_key, target_json, payload_json, "
                "status, attempts, next_at, last_error, created_at, updated_at, progress) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    job.id,
                    job.message_id,
                    job.route_id,
                    key,
                    _target_to_json(target),
                    _payload_to_json(job.payload),
                    job.status,
                    job.attempts,
                    job.next_at,
                    job.last_error,
                    job.created_at,
                    now,
                    job.progress,
                ),
            )
        return job

    def claim_next(
        self,
        now: float | None = None,
        *,
        allow: Callable[[str], bool] | None = None,
    ) -> DeliveryJob | None:
        """取出下一条到期的待发任务并标记为「发送中」（尝试次数 +1）；没有则返回 None。

        allow 用来按目标跳过暂时不能发的任务（限流）；不传表示都放行。
        """
        now = float(self._clock() if now is None else now)
        with self._store.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE status = 'pending' AND next_at <= ? "
                "ORDER BY created_at, rowid",
                (now,),
            ).fetchall()
            row = None
            for candidate in rows:
                if allow is not None and not allow(str(candidate["target_key"])):
                    continue
                row = candidate
                break
            if row is None:
                return None
            attempts = int(row["attempts"]) + 1
            conn.execute(
                "UPDATE jobs SET status = 'sending', attempts = ?, updated_at = ? WHERE id = ?",
                (attempts, now, row["id"]),
            )
            data = dict(row)
            data["status"] = "sending"
            data["attempts"] = attempts
            return _row_to_job(data)

    def mark_done(self, job_id: str) -> None:
        """发送成功：删除任务（已送达，不再保留）。"""
        self._store.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    def mark_retry(
        self,
        job_id: str,
        error: str,
        *,
        next_at: float,
        now: float | None = None,
        progress: int | None = None,
    ) -> DeliveryJob | None:
        """这次失败但还能重试：放回待发，定好下次尝试时间，保留失败原因。

        progress 不为 None 时记下「已经发出几条」，重试从下一条接着发，不重发已成功的。
        """
        now = float(self._clock() if now is None else now)
        if progress is None:
            self._store.execute(
                "UPDATE jobs SET status = 'pending', next_at = ?, last_error = ?, updated_at = ? WHERE id = ?",
                (float(next_at), str(error or ""), now, job_id),
            )
        else:
            self._store.execute(
                "UPDATE jobs SET status = 'pending', next_at = ?, last_error = ?, progress = ?, updated_at = ? "
                "WHERE id = ?",
                (float(next_at), str(error or ""), max(0, int(progress)), now, job_id),
            )
        return self.get(job_id)

    def mark_failed(
        self,
        job_id: str,
        error: str,
        *,
        now: float | None = None,
        failure_kind: str = "",
    ) -> DeliveryJob | None:
        """最终失败（死信）：记为失败并保存原因（面向用户的中文说明），不再重发。

        failure_kind：失败分类（retryable / uncertain / non_retryable），决定待处理事项里能不能「立即重试」。
        """
        now = float(self._clock() if now is None else now)
        self._store.execute(
            "UPDATE jobs SET status = 'failed', last_error = ?, updated_at = ?, failure_kind = ?, "
            "next_at = 0 WHERE id = ?",
            (str(error or ""), now, str(failure_kind or ""), job_id),
        )
        return self.get(job_id)

    def requeue_failed(self, job_id: str, *, now: float | None = None) -> tuple[DeliveryJob | None, bool]:
        """把一条最终失败的任务放回发送队列立刻重发（复用同一个任务、幂等键和已保存的本地内容）。

        返回 (任务最新状态, 这次是否真的改了)。重复点「立即重试」不会产生重复任务：
        已经在队列里的直接返回当前状态，changed=False。
        """
        now = float(self._clock() if now is None else now)
        with self._store.transaction() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return None, False
            if str(row["status"]) != "failed" or int(row["ignored"] or 0):
                return _row_to_job(row), False
            conn.execute(
                "UPDATE jobs SET status = 'pending', attempts = 0, next_at = ?, failure_kind = '', updated_at = ? "
                "WHERE id = ?",
                (now, now, job_id),
            )
        return self.get(job_id), True

    def ignore_failed(self, job_id: str, *, now: float | None = None) -> tuple[DeliveryJob | None, bool]:
        """把一条最终失败的任务标为已忽略（不再出现在待处理里；仍算失败）。

        返回 (任务最新状态, 这次是否真的改了)；重复忽略直接返回当前状态（幂等）。
        """
        now = float(self._clock() if now is None else now)
        with self._store.transaction() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return None, False
            if str(row["status"]) != "failed":
                return _row_to_job(row), False
            if int(row["ignored"] or 0):
                return _row_to_job(row), False
            conn.execute(
                "UPDATE jobs SET ignored = 1, ignored_at = ?, updated_at = ? WHERE id = ?",
                (now, now, job_id),
            )
        return self.get(job_id), True

    def unignore_failed(self, job_id: str, *, now: float | None = None) -> tuple[DeliveryJob | None, bool]:
        """撤销忽略：重新放回待处理（仍是最终失败状态，可以再重试或忽略）。

        返回 (任务最新状态, 这次是否真的改了)；没被忽略过时 changed=False（幂等）。
        """
        now = float(self._clock() if now is None else now)
        with self._store.transaction() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return None, False
            if str(row["status"]) != "failed" or not int(row["ignored"] or 0):
                return _row_to_job(row), False
            conn.execute(
                "UPDATE jobs SET ignored = 0, ignored_at = 0, updated_at = ? WHERE id = ?",
                (now, job_id),
            )
        return self.get(job_id), True

    def failed_jobs(self, *, include_ignored: bool = True, limit: int = 500) -> list[DeliveryJob]:
        """最终失败的任务（按时间倒序，最近的在前面）。"""
        sql = "SELECT * FROM jobs WHERE status = 'failed'"
        if not include_ignored:
            sql += " AND ignored = 0"
        sql += " ORDER BY updated_at DESC, rowid DESC LIMIT ?"
        return [_row_to_job(r) for r in self._store.query(sql, (int(limit),))]

    def retrying_jobs(self, limit: int = 200) -> list[DeliveryJob]:
        """正在重试的任务（失败过、还在队列里等下次发送：自动重试或手动重试；下次最早的在前面）。"""
        rows = self._store.query(
            "SELECT * FROM jobs WHERE status = 'pending' AND last_error != '' "
            "ORDER BY next_at, created_at, rowid LIMIT ?",
            (int(limit),),
        )
        return [_row_to_job(r) for r in rows]

    def ignored_count(self, *, since: float | None = None, until: float | None = None) -> int:
        """已忽略的失败任务数（可只数某个时间段内忽略的）。"""
        sql = "SELECT COUNT(*) AS n FROM jobs WHERE status = 'failed' AND ignored = 1"
        params: list[Any] = []
        if since is not None:
            sql += " AND ignored_at >= ?"
            params.append(float(since))
        if until is not None:
            sql += " AND ignored_at < ?"
            params.append(float(until))
        rows = self._store.query(sql, tuple(params))
        return int(rows[0]["n"]) if rows else 0

    def retrying_count(self) -> int:
        """正在重试的任务数（失败过、还在队列里等下次发送：自动重试或手动重试）。"""
        rows = self._store.query(
            "SELECT COUNT(*) AS n FROM jobs WHERE status = 'pending' AND last_error != ''"
        )
        return int(rows[0]["n"]) if rows else 0

    def failed_count(self, *, include_ignored: bool = False) -> int:
        """最终失败的任务数（此刻数量，不按天）；默认不含已忽略的。"""
        sql = "SELECT COUNT(*) AS n FROM jobs WHERE status = 'failed'"
        if not include_ignored:
            sql += " AND ignored = 0"
        rows = self._store.query(sql)
        return int(rows[0]["n"]) if rows else 0

    # ------------------------------------------------------------------
    # 消息级结果（已转发 / 部分成功 / 发送失败 按消息统计）
    # ------------------------------------------------------------------
    def record_outcome(
        self,
        message_id: str,
        target_key: str,
        ok: bool,
        *,
        now: float | None = None,
    ) -> tuple[str, str] | None:
        """记下「这条消息 × 这个目标」的最终结果；这条消息没有别的待发任务时返回 (之前结果, 现在结果)。

        结果：forwarded（所有目标都成功）/ partial（有的成功有的失败）/ failed（全部失败）。
        之前没有结果时第一个元素是空串；结果没变化返回 None（不重复计数）。
        重试成功后（failed → forwarded）会返回变化，供计数做加减。
        """
        now = float(self._clock() if now is None else now)
        with self._store.transaction() as conn:
            conn.execute(
                "INSERT INTO message_outcomes (message_id, target_key, state, ts) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(message_id, target_key) DO UPDATE SET state = excluded.state, ts = excluded.ts",
                (str(message_id), str(target_key), "ok" if ok else "failed", now),
            )
            active = conn.execute(
                "SELECT COUNT(*) AS n FROM jobs WHERE message_id = ? AND status IN ('pending', 'sending')",
                (str(message_id),),
            ).fetchone()
            if active is not None and int(active["n"]) > 0:
                return None
            rows = conn.execute(
                "SELECT state FROM message_outcomes WHERE message_id = ?", (str(message_id),)
            ).fetchall()
            ok_n = sum(1 for r in rows if str(r["state"]) == "ok")
            fail_n = sum(1 for r in rows if str(r["state"]) != "ok")
            if ok_n == 0 and fail_n == 0:
                return None
            outcome = "forwarded" if fail_n == 0 else ("partial" if ok_n > 0 else "failed")
            prev_row = conn.execute(
                "SELECT outcome FROM message_finalized WHERE message_id = ?", (str(message_id),)
            ).fetchone()
            prev = str(prev_row["outcome"]) if prev_row is not None else ""
            if prev == outcome:
                return None
            conn.execute(
                "INSERT INTO message_finalized (message_id, outcome, ts) VALUES (?, ?, ?) "
                "ON CONFLICT(message_id) DO UPDATE SET outcome = excluded.outcome, ts = excluded.ts",
                (str(message_id), outcome, now),
            )
        return prev, outcome

    def prune_outcomes(self, now: float | None = None, *, keep_seconds: float = 30 * 86400) -> int:
        """清理很久以前的消息结果记录（消息级统计只保留最近 30 天用于重试后修正）。"""
        now = float(self._clock() if now is None else now)
        cutoff = now - float(keep_seconds)
        with self._store.transaction() as conn:
            a = conn.execute("DELETE FROM message_outcomes WHERE ts < ?", (cutoff,)).rowcount
            b = conn.execute("DELETE FROM message_finalized WHERE ts < ?", (cutoff,)).rowcount
        return int(a or 0) + int(b or 0)

    def next_due(self, now: float | None = None) -> float | None:
        """下一条待发任务还要等多少秒（没有待发任务返回 None；已到期返回 0.0）。"""
        rows = self._store.query("SELECT MIN(next_at) AS nxt FROM jobs WHERE status = 'pending'")
        if not rows or rows[0]["nxt"] is None:
            return None
        now = float(self._clock() if now is None else now)
        return max(0.0, float(rows[0]["nxt"]) - now)

    def requeue_stale(self, now: float | None = None) -> int:
        """把上次进程退出时卡在「发送中」的任务放回待发，返回放回了几条。"""
        now = float(self._clock() if now is None else now)
        return self._store.execute(
            "UPDATE jobs SET status = 'pending', next_at = ?, updated_at = ? WHERE status = 'sending'",
            (now, now),
        )

    def get(self, job_id: str) -> DeliveryJob | None:
        rows = self._store.query("SELECT * FROM jobs WHERE id = ?", (job_id,))
        return _row_to_job(rows[0]) if rows else None

    def list(self, status: str | None = None, limit: int = 200) -> list[DeliveryJob]:
        """按入队顺序列出任务（可按状态过滤）。"""
        if status:
            rows = self._store.query(
                "SELECT * FROM jobs WHERE status = ? ORDER BY created_at, rowid LIMIT ?",
                (status, int(limit)),
            )
        else:
            rows = self._store.query(
                "SELECT * FROM jobs ORDER BY created_at, rowid LIMIT ?",
                (int(limit),),
            )
        return [_row_to_job(r) for r in rows]

    def counts(self) -> dict[str, int]:
        """各状态任务数：pending（待发）/ sending（发送中）/ failed（失败）。"""
        out = {"pending": 0, "sending": 0, "failed": 0}
        for row in self._store.query("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"):
            out[str(row["status"])] = int(row["n"])
        return out

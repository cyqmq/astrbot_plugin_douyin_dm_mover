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
        progress=int(row["progress"]) if "progress" in keys and row["progress"] is not None else 0,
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

    def mark_failed(self, job_id: str, error: str, *, now: float | None = None) -> DeliveryJob | None:
        """最终失败（死信）：记为失败并保存原因（面向用户的中文说明），不再重发。"""
        now = float(self._clock() if now is None else now)
        self._store.execute(
            "UPDATE jobs SET status = 'failed', last_error = ?, updated_at = ? WHERE id = ?",
            (str(error or ""), now, job_id),
        )
        return self.get(job_id)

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

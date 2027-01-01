"""投递队列：持久化在 state.db 的 jobs 表里（入队即落盘，重启不丢）。

- 入队即落盘：断电 / 重启后还没发完的任务还在；
- 同一条消息 × 同一个目标只保留一个任务（重复投递、重复命中、失败后再入队都被挡掉）；
- 取任务即标记「发送中」并记一次尝试；启动时把上次卡在「发送中」的任务放回待发
  （至少一次投递：宁可重发，不丢）；
- 发送成功后删除任务（已送达）；发送失败记下原因（重试、限速、死信在后续步骤补上）。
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
                "status, attempts, next_at, last_error, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                ),
            )
        return job

    def claim_next(self, now: float | None = None) -> DeliveryJob | None:
        """取出下一条到期的待发任务并标记为「发送中」（尝试次数 +1）；没有则返回 None。"""
        now = float(self._clock() if now is None else now)
        with self._store.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE status = 'pending' AND next_at <= ? "
                "ORDER BY created_at, rowid LIMIT 1",
                (now,),
            ).fetchone()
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

    def mark_failed(self, job_id: str, error: str, *, now: float | None = None) -> DeliveryJob | None:
        """发送失败：记为失败并保存原因（面向用户的中文说明）。"""
        now = float(self._clock() if now is None else now)
        self._store.execute(
            "UPDATE jobs SET status = 'failed', last_error = ?, updated_at = ? WHERE id = ?",
            (str(error or ""), now, job_id),
        )
        return self.get(job_id)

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

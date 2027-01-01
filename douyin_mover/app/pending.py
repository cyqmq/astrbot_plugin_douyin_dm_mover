"""待处理问题存储（SQLite 的 pending_issues 表）。

除「发送失败」（在 jobs 表里）和「登录失效」（由账号状态派生）之外的问题，例如：
- 媒体下载失败（media_download_failed）
- 语音转码失败（voice_transcode_failed）

都记在这里，和发送失败一起出现在「待处理事项」接口里。
同一类问题重复上报时复用同一条未处理的记录（不刷屏、可重复调用）。
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any

from ..core.model import PENDING_TYPE_TEXT, PENDING_TYPES, PendingIssue, new_id
from ..store import Store

__all__ = ["PendingStore", "issue_to_dict"]

logger = logging.getLogger("douyin_mover.pending")


def issue_to_dict(issue: PendingIssue) -> dict[str, Any]:
    return {
        "id": issue.id,
        "type": issue.type,
        "type_text": PENDING_TYPE_TEXT.get(issue.type, "需要处理"),
        "status": issue.status,
        "summary": issue.summary,
        "detail": dict(issue.detail),
        "created_at": issue.created_at,
        "updated_at": issue.updated_at,
    }


class PendingStore:
    """待处理问题的读写。"""

    def __init__(
        self,
        store: Store,
        *,
        clock: Callable[[], float] = time.time,
        on_add: Callable[[PendingIssue], None] | None = None,
    ):
        self._store = store
        self._clock = clock
        # 新问题第一次写入时回调（重复上报复用已有记录时不回调），服务层用它写活动记录
        self._on_add = on_add

    def add(
        self,
        issue_type: str,
        summary: str,
        detail: dict[str, Any] | None = None,
        *,
        now: float | None = None,
    ) -> PendingIssue:
        """记一条待处理问题；同类型 + 同摘要的未处理记录已存在时直接返回它（幂等）。"""
        kind = str(issue_type or "").strip()
        if kind not in PENDING_TYPES or kind in ("send_failed", "login_expired"):
            raise ValueError(f"不支持的问题类型：{issue_type}")
        when = float(self._clock() if now is None else now)
        text = str(summary or "").strip() or PENDING_TYPE_TEXT.get(kind, "需要处理")
        data = dict(detail or {})
        created = False
        with self._store.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM pending_issues WHERE type = ? AND status = 'open' AND summary = ? LIMIT 1",
                (kind, text),
            ).fetchone()
            if row is not None:
                conn.execute(
                    "UPDATE pending_issues SET detail_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(data, ensure_ascii=False), when, row["id"]),
                )
                issue_id = str(row["id"])
            else:
                issue_id = new_id("issue")
                created = True
                conn.execute(
                    "INSERT INTO pending_issues (id, type, status, summary, detail_json, created_at, updated_at) "
                    "VALUES (?, ?, 'open', ?, ?, ?, ?)",
                    (issue_id, kind, text, json.dumps(data, ensure_ascii=False), when, when),
                )
        issue = self.get(issue_id)
        assert issue is not None
        if created and self._on_add is not None:
            try:
                self._on_add(issue)
            except Exception:  # 回调失败不影响问题入库
                logger.warning("[douyin_mover] 问题入库后的回调失败", exc_info=True)
        return issue

    def get(self, issue_id: str) -> PendingIssue | None:
        rows = self._store.query("SELECT * FROM pending_issues WHERE id = ?", (str(issue_id),))
        return self._row(rows[0]) if rows else None

    def list_open(self, limit: int = 200) -> list[PendingIssue]:
        rows = self._store.query(
            "SELECT * FROM pending_issues WHERE status = 'open' ORDER BY updated_at DESC, rowid DESC LIMIT ?",
            (int(limit),),
        )
        return [self._row(r) for r in rows]

    def set_status(self, issue_id: str, status: str, *, now: float | None = None) -> tuple[PendingIssue | None, bool]:
        """改问题状态（ignored / resolved）；已经是目标状态时返回 changed=False（幂等）。"""
        when = float(self._clock() if now is None else now)
        with self._store.transaction() as conn:
            row = conn.execute("SELECT * FROM pending_issues WHERE id = ?", (str(issue_id),)).fetchone()
            if row is None:
                return None, False
            if str(row["status"]) == status:
                return self._row(row), False
            conn.execute(
                "UPDATE pending_issues SET status = ?, updated_at = ? WHERE id = ?",
                (str(status), when, str(issue_id)),
            )
        return self.get(issue_id), True

    def ignore(self, issue_id: str, *, now: float | None = None) -> tuple[PendingIssue | None, bool]:
        return self.set_status(issue_id, "ignored", now=now)

    def resolve(self, issue_id: str, *, now: float | None = None) -> tuple[PendingIssue | None, bool]:
        return self.set_status(issue_id, "resolved", now=now)

    def restore(self, issue_id: str, *, now: float | None = None) -> tuple[PendingIssue | None, bool]:
        """撤销忽略：重新变回待处理（open）。"""
        return self.set_status(issue_id, "open", now=now)

    @staticmethod
    def _row(row: Any) -> PendingIssue:
        try:
            detail = json.loads(row["detail_json"]) if row["detail_json"] else {}
        except ValueError:
            detail = {}
        return PendingIssue(
            id=str(row["id"]),
            type=str(row["type"]),
            status=str(row["status"]),
            summary=str(row["summary"]),
            detail=detail if isinstance(detail, dict) else {},
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

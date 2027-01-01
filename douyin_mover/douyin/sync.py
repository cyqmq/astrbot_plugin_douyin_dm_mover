"""Frontier 断线补拉与游标检查点（移植自 zhin-im ConnectionManager 思路）。

- 首次连接成功（checkpoints 为空）：`cmd=203` 拉最近会话，初始化每会话最新 index。
- 断线重连成功后：`cmd=203` 取最近 N 个会话，与 checkpoint 比较；
  有新消息/新会话则 `cmd=301` 拉取最近 M 条，通过独立批处理回调交付，
  **不触发实时路由/转发**。
- 实时消息到达时推进 checkpoint；十进制字符串比较，避免 int64 溢出。
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from typing import Any

from .frontier import message_raw


def compare_decimal(left: str, right: str) -> int:
    """按十进制字符串比较大小；返回 -1/0/1。"""
    a = str(left or "").lstrip("0") or "0"
    b = str(right or "").lstrip("0") or "0"
    if len(a) != len(b):
        return 1 if len(a) > len(b) else -1
    if a == b:
        return 0
    return 1 if a > b else -1


def _norm_index(value: Any) -> str:
    s = str(value if value is not None else "").strip()
    if not s.isdigit():
        return ""
    return s.lstrip("0") or "0"


def message_index(msg: dict[str, Any]) -> str:
    """取消息在会话内的 index（优先 v2，回退 v1）。"""
    return _norm_index(msg.get("index_in_conversation_v2")) or _norm_index(
        msg.get("index_in_conversation")
    )


class CheckpointStore:
    """checkpoint 持久化（JSON 文件，原子写）。"""

    def __init__(self, path: str | None = None):
        self.path = path
        self._data: dict[str, str] = {}
        self._ts = 0.0
        if path:
            self._load()

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            cps = data.get("checkpoints") if isinstance(data, dict) else None
            if isinstance(cps, dict):
                self._data = {str(k): str(v) for k, v in cps.items() if str(v).isdigit()}
            self._ts = float(data.get("ts") or 0) if isinstance(data, dict) else 0.0
        except Exception:
            self._data = {}

    def load(self) -> dict[str, str]:
        return dict(self._data)

    @property
    def last_ts(self) -> float:
        """最近一次保存时间（0 = 从未保存）。"""
        return float(self._ts or 0.0)

    def save(self, checkpoints: dict[str, str]) -> None:
        self._data = dict(checkpoints)
        self._ts = time.time()
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(
                    {"ts": self._ts, "checkpoints": self._data},
                    f,
                    ensure_ascii=False,
                )
            os.replace(tmp, self.path)
        except Exception:
            pass


class FrontierInboxSync:
    """维护会话 checkpoint，执行首次 seed 与重连补拉。"""

    def __init__(
        self,
        data_dir: str | None = None,
        *,
        recover_enabled: bool = True,
        recover_conversations: int = 50,
        recover_messages: int = 50,
        persist: bool = True,
        store: CheckpointStore | None = None,
        on_status: Callable[[str, str], None] | None = None,
    ):
        self.recover_enabled = bool(recover_enabled)
        self.recover_conversations = max(1, min(50, int(recover_conversations or 50)))
        self.recover_messages = max(1, min(50, int(recover_messages or 50)))
        self.persist = bool(persist)
        self._on_status = on_status
        self._lock = threading.RLock()
        path = os.path.join(data_dir, "frontier_checkpoints.json") if data_dir and persist else None
        self._store = store or CheckpointStore(path)
        self.checkpoints: dict[str, str] = self._store.load() if persist else {}
        self.stats: dict[str, Any] = {
            "seeded": bool(self.checkpoints),
            "last_seed_ts": None,
            "last_recover_ts": None,
            "last_sync_ts": None,
            "last_error": "",
            "recover_runs": 0,
            "recover_failures": 0,
            "recovered_messages": 0,
            "recovered_threads": 0,
            "recover_batches": 0,
            "last_recovered": 0,
            "in_progress": False,
        }

    def _emit(self, kind: str, detail: str) -> None:
        if self._on_status:
            try:
                self._on_status(kind, detail)
            except Exception:
                pass

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            snap = dict(self.stats)
            snap["checkpoints"] = len(self.checkpoints)
            snap["recover_enabled"] = self.recover_enabled
            snap["recover_conversations"] = self.recover_conversations
            snap["recover_messages"] = self.recover_messages
            snap["persisted"] = self.persist
            return snap

    def needs_seed(self) -> bool:
        with self._lock:
            return len(self.checkpoints) == 0

    def last_sync_ts(self) -> float:
        """最近一次同步/保存位置的时间（用于估算离线时长）。"""
        with self._lock:
            ts = self.stats.get("last_sync_ts")
            if ts:
                return float(ts)
            return float(self._store.last_ts) if self.persist else 0.0

    def message_index(self, raw: dict[str, Any]) -> str:
        return message_index(raw)

    def advance(self, conversation_id: str, index: Any) -> bool:
        """推进会话 checkpoint；返回是否更新。"""
        cid = str(conversation_id or "")
        idx = _norm_index(index)
        if not cid or not idx:
            return False
        with self._lock:
            current = self.checkpoints.get(cid)
            if current is not None and compare_decimal(idx, current) <= 0:
                return False
            self.checkpoints[cid] = idx
            self.stats["last_sync_ts"] = time.time()
            if self.persist:
                self._store.save(self.checkpoints)
            return True

    def advance_message(self, raw: dict[str, Any]) -> bool:
        return self.advance(str(raw.get("conversation_id") or ""), self.message_index(raw))

    def _merge_seed_threads(self, threads: list[dict[str, Any]]) -> int:
        """在锁内合并 seed 结果（网络请求在锁外完成，避免阻塞实时消息推进）。"""
        count = 0
        with self._lock:
            for thread in threads:
                latest = thread.get("last_message") or {}
                idx = message_index(latest) or _norm_index(thread.get("latest_index"))
                cid = str(thread.get("conversation_id") or "")
                if not idx or not cid:
                    continue
                current = self.checkpoints.get(cid)
                if current is None or compare_decimal(idx, current) > 0:
                    self.checkpoints[cid] = idx
                    count += 1
            self.stats["seeded"] = True
            self.stats["last_seed_ts"] = time.time()
            self.stats["last_sync_ts"] = time.time()
            self.stats["last_error"] = ""
            if self.persist:
                self._store.save(self.checkpoints)
        return count

    def seed(self, client) -> dict[str, Any]:
        """首次连接 seed checkpoints（checkpoints 为空才执行）。"""
        with self._lock:
            if self.checkpoints:
                self.stats["seeded"] = True
                return {"threads": 0, "checkpoints": 0, "skipped": True}
            self.stats["in_progress"] = True
        try:
            listed = client.list_threads(count=50)
            status_code = int(listed.get("status_code") or 0)
            if status_code != 0:
                raise RuntimeError(
                    f"list_threads status={status_code} {listed.get('status_msg', '')}".strip()
                )
            threads = listed.get("threads") or []
            count = self._merge_seed_threads(threads)
            result = {"threads": len(threads), "checkpoints": count}
            self._emit("recovery", f"checkpoint seed ok: {count} conversations")
            return result
        except Exception as e:
            with self._lock:
                self.stats["last_error"] = f"seed failed: {e}"
            self._emit("error", f"checkpoint seed failed: {e}")
            raise
        finally:
            with self._lock:
                self.stats["in_progress"] = False

    def recover(
        self,
        client,
        *,
        on_history_batch: Callable[[list[dict[str, Any]], dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """重连后补拉遗漏消息；结果通过 on_history_batch 批回调交付。

        注意：网络请求（cmd=203/301）不持锁，锁只在读写 checkpoint/stats 时短暂获取，
        避免补拉期间阻塞接收线程的实时消息推进。
        """
        with self._lock:
            self.stats["in_progress"] = True
            self.stats["recover_runs"] += 1
            self.stats["last_recovered"] = 0
        recovered_total = 0
        recovered_threads = 0
        batches = 0
        error = ""
        try:
            listed = client.list_threads(count=self.recover_conversations)
            status_code = int(listed.get("status_code") or 0)
            if status_code != 0:
                raise RuntimeError(
                    f"list_threads status={status_code} {listed.get('status_msg', '')}".strip()
                )
            threads = listed.get("threads") or []
            for thread in threads:
                cid = str(thread.get("conversation_id") or "")
                if not cid:
                    continue
                latest = thread.get("last_message") or {}
                latest_index = message_index(latest) or _norm_index(thread.get("latest_index"))
                with self._lock:
                    known = self.checkpoints.get(cid)
                is_new = known is None
                if not is_new and latest_index and compare_decimal(latest_index, known) <= 0:
                    continue
                if not latest_index and not is_new:
                    continue
                if not self.recover_enabled:
                    # 仅推进 checkpoint，不拉历史
                    if latest_index:
                        self.advance(cid, latest_index)
                    continue
                history = client.get_messages(
                    cid,
                    conversation_type=thread.get("conversation_type"),
                    conversation_short_id=thread.get("conversation_short_id"),
                    count=self.recover_messages,
                )
                if int(history.get("status_code") or 0) != 0:
                    continue
                raws: list[dict[str, Any]] = []
                for msg in history.get("messages") or []:
                    raws.append(
                        message_raw(
                            msg,
                            cmd=301,
                            conversation_id=cid,
                            conversation_type=thread.get("conversation_type"),
                            conversation_short_id=thread.get("conversation_short_id"),
                        )
                    )
                if raws:
                    recovered_total += len(raws)
                    recovered_threads += 1
                    batches += 1
                    if on_history_batch is not None:
                        try:
                            on_history_batch(raws, thread)
                        except Exception:
                            pass
                for raw in raws:
                    self.advance_message(raw)
                if latest_index:
                    self.advance(cid, latest_index)
            with self._lock:
                self.stats["last_recover_ts"] = time.time()
                self.stats["last_sync_ts"] = time.time()
                self.stats["last_error"] = ""
                self.stats["recovered_messages"] += recovered_total
                self.stats["recovered_threads"] += recovered_threads
                self.stats["recover_batches"] += batches
                self.stats["last_recovered"] = recovered_total
                if self.checkpoints:
                    self.stats["seeded"] = True
            self._emit(
                "recovery",
                f"catch-up ok: threads={recovered_threads} messages={recovered_total}",
            )
            return {
                "threads": recovered_threads,
                "messages": recovered_total,
                "batches": batches,
                "listed": len(threads),
            }
        except Exception as e:
            error = str(e)
            with self._lock:
                self.stats["recover_failures"] += 1
                self.stats["last_error"] = f"recover failed: {error}"
            self._emit("error", f"catch-up failed: {error}")
            return {
                "threads": recovered_threads,
                "messages": recovered_total,
                "batches": batches,
                "error": error,
            }
        finally:
            with self._lock:
                self.stats["in_progress"] = False


__all__ = [
    "CheckpointStore",
    "FrontierInboxSync",
    "compare_decimal",
    "message_index",
]

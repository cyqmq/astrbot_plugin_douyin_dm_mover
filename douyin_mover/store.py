"""SQLite 持久化：数据目录下的单一文件 state.db（表结构、版本、事务封装）。

- 一个 state.db 文件 = 一个 Store；所有访问由内部一把锁串行化（SQLite 连接跨线程共享）。
- 各模块只通过自己的查询方法读写各自负责的表，表结构集中在这里建好。
- 写入用短事务（BEGIN IMMEDIATE … COMMIT），断电/崩溃不会留下半个任务。
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

SCHEMA_VERSION = 4

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL,
    route_id TEXT NOT NULL,
    target_key TEXT NOT NULL,
    target_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_at REAL NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    progress INTEGER NOT NULL DEFAULT 0,
    ignored INTEGER NOT NULL DEFAULT 0,
    ignored_at REAL NOT NULL DEFAULT 0,
    failure_kind TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_jobs_status_next ON jobs(status, next_at, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_message_target ON jobs(message_id, target_key);
CREATE TABLE IF NOT EXISTS sent_keys (
    key TEXT PRIMARY KEY,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sent_keys_ts ON sent_keys(ts);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    ok INTEGER NOT NULL,
    summary TEXT NOT NULL,
    detail_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activity_ts ON activity(ts);
CREATE TABLE IF NOT EXISTS metrics_daily (
    day TEXT NOT NULL,
    name TEXT NOT NULL,
    value INTEGER NOT NULL,
    PRIMARY KEY (day, name)
);
CREATE TABLE IF NOT EXISTS pending_issues (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS message_outcomes (
    message_id TEXT NOT NULL,
    target_key TEXT NOT NULL,
    state TEXT NOT NULL,
    ts REAL NOT NULL,
    PRIMARY KEY (message_id, target_key)
);
CREATE TABLE IF NOT EXISTS message_finalized (
    message_id TEXT PRIMARY KEY,
    outcome TEXT NOT NULL,
    ts REAL NOT NULL
);
"""


class Store:
    """state.db 的封装：建表、版本检查、事务、查询。"""

    def __init__(self, path: str | os.PathLike):
        self.path = str(path)
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            row = self._conn.execute("SELECT value FROM kv WHERE key = 'schema_version'").fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO kv (key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
            elif _to_int(row["value"]) > SCHEMA_VERSION:
                self._conn.close()
                raise RuntimeError(
                    f"数据文件版本 {row['value']} 比当前程序支持的版本 {SCHEMA_VERSION} 新，请升级插件"
                )
            elif _to_int(row["value"]) < SCHEMA_VERSION:
                # 旧版本数据文件：上面的建表语句已补齐缺的表，这里补旧表新增的列并更新版本号
                self._add_missing_columns()
                self._conn.execute(
                    "UPDATE kv SET value = ? WHERE key = 'schema_version'",
                    (str(SCHEMA_VERSION),),
                )

    def _add_missing_columns(self) -> None:
        """给旧版本数据文件补上后来新增的列（只加不改，已有数据不动）。"""
        columns = {str(r["name"]) for r in self._conn.execute("PRAGMA table_info(jobs)").fetchall()}
        for name, ddl in (
            ("progress", "ALTER TABLE jobs ADD COLUMN progress INTEGER NOT NULL DEFAULT 0"),
            ("ignored", "ALTER TABLE jobs ADD COLUMN ignored INTEGER NOT NULL DEFAULT 0"),
            ("ignored_at", "ALTER TABLE jobs ADD COLUMN ignored_at REAL NOT NULL DEFAULT 0"),
            ("failure_kind", "ALTER TABLE jobs ADD COLUMN failure_kind TEXT NOT NULL DEFAULT ''"),
        ):
            if name not in columns:
                self._conn.execute(ddl)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """写事务：成功提交，异常回滚。"""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, params).fetchall())

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self._lock:
            return self._conn.execute(sql, params).rowcount

    def get_kv(self, key: str, default: str | None = None) -> str | None:
        rows = self.query("SELECT value FROM kv WHERE key = ?", (key,))
        return str(rows[0]["value"]) if rows else default

    def set_kv(self, key: str, value: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default

"""缓存管理：去重窗口 + 失败发送缓存（持久化到 data/）。"""
from __future__ import annotations

import json
import os
import time

from astrbot.api import logger


def _safe_attempts(value) -> int:
    """把 attempts 字段安全转成非负整数（旧条目/损坏值回退 0）。"""
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _entry_msg_id(entry: dict) -> str | None:
    """取失败条目的 message_id；msg 非 dict 时返回 None（避免损坏条目抛异常）。"""
    msg = entry.get("msg")
    if not isinstance(msg, dict):
        return None
    return msg.get("message_id")


class CacheManager:
    def __init__(self, data_dir: str, window_seconds: int = 300, persist: bool = True):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.window_seconds = max(1, int(window_seconds))
        self.persist = persist
        self._seen: dict[str, float] = {}
        self.failed_path = os.path.join(data_dir, "failed_sends.json")
        self._failed: list[dict] = self._load_failed()

    # ---- 去重 ----
    def seen(self, key: str) -> bool:
        """若 key 在窗口内已见 → True；否则记录并返回 False。"""
        now = time.time()
        last = self._seen.get(key)
        if last is not None and now - last < self.window_seconds:
            return True
        self._seen[key] = now
        self._prune(now)
        return False

    def _prune(self, now: float) -> None:
        if len(self._seen) > 10000:
            stale = [k for k, t in self._seen.items() if now - t >= self.window_seconds]
            for k in stale:
                self._seen.pop(k, None)

    # ---- 失败发送 ----
    def _load_failed(self) -> list[dict]:
        if not (self.persist and os.path.exists(self.failed_path)):
            return []
        try:
            with open(self.failed_path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                logger.warning(f"[dyf] 失败缓存格式异常（非列表），已忽略: {self.failed_path}")
                return []
            # 兼容旧条目：补齐 attempts / payload 默认值，仅接受 dict 条目
            entries = []
            for item in data:
                if not isinstance(item, dict):
                    continue
                item.setdefault("attempts", 0)
                item.setdefault("payload", None)
                item["attempts"] = _safe_attempts(item.get("attempts"))
                entries.append(item)
            return entries
        except Exception as e:
            logger.warning(f"[dyf] 读取失败缓存失败（按空处理）: {self.failed_path}: {e}")
            return []

    def add_failed(self, target: str, msg: dict, payload: dict | None = None) -> None:
        """登记一条待重试投递。

        payload: 可选的「投递配方」{"version": 1, "items": [...]}，由转发编排在失败时生成，
        重试端按配方重建渲染结果（保留模板卡/卡片图/分批语义）；缺省时重试端回退整体重建。
        """
        entry = {
            "target": target,
            "msg": msg,
            "ts": int(time.time()),
            "attempts": 0,
        }
        if payload is not None:
            entry["payload"] = payload
        self._failed.append(entry)
        if len(self._failed) > 500:
            self._failed = self._failed[-500:]
        self._save_failed()

    def increment_attempts(self, target: str, msg_id: str) -> int:
        """记录一次重试失败：匹配条目 attempts +1 并落盘，返回其中最大已尝试次数。"""
        n = 0
        changed = False
        for f in self._failed:
            if not isinstance(f, dict):
                continue
            if f.get("target") == target and _entry_msg_id(f) == msg_id:
                f["attempts"] = _safe_attempts(f.get("attempts")) + 1
                n = max(n, f["attempts"])
                changed = True
        if changed:
            self._save_failed()
        return n

    def remove_failed(self, target: str, msg_id: str) -> None:
        before = len(self._failed)
        self._failed = [
            f
            for f in self._failed
            if not (
                isinstance(f, dict)
                and f.get("target") == target
                and _entry_msg_id(f) == msg_id
            )
        ]
        if len(self._failed) != before:
            self._save_failed()

    def get_failed(self) -> list[dict]:
        return list(self._failed)

    def _save_failed(self) -> None:
        if not self.persist:
            return
        tmp = f"{self.failed_path}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._failed, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.failed_path)
        except Exception as e:
            logger.warning(f"[dyf] 写入失败缓存失败: {self.failed_path}: {e}")
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass

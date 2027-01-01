"""抖音登录会话的本地保存（session.json）。

- 只存本地数据目录（不写配置、不写日志），仅登录/登出时写盘。
- 字段：cookie_str / uid / sec_uid / device_id / nickname / avatar / saved_at。
- 原子写入（先写 .tmp 再替换），损坏时当作未登录，不抛异常。
"""
from __future__ import annotations

import hashlib
import json
import os
import time

SESSION_FILE = "session.json"
DEVICE_CACHE_FILE = "device_id.json"

_SAFE_FIELDS = ("cookie_str", "uid", "sec_uid", "device_id", "nickname", "avatar")


def cookie_value(cookie_str: str, name: str) -> str:
    """从 "k1=v1; k2=v2" 里取单个 cookie 值，取不到返回空串。"""
    if not cookie_str or not name:
        return ""
    for part in str(cookie_str).split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, _, v = part.partition("=")
        if k.strip() == name:
            return v.strip()
    return ""


def derive_device_id(seed: str) -> str:
    """由登录凭据稳定派生 19 位十进制设备号（握手要求纯数字）。"""
    return str(int(hashlib.sha256(str(seed or "anonymous").encode("utf-8")).hexdigest(), 16) % 10**19)


class SessionStore:
    """会话文件读写（data_dir/session.json）。"""

    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, SESSION_FILE)

    def load(self) -> dict | None:
        """读取已保存会话；文件不存在、损坏或缺少登录凭据时返回 None。"""
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        if not str(data.get("cookie_str") or "").strip():
            return None
        return data

    def has_valid(self) -> bool:
        """有效 = 有 sessionid（抖音桌面端登录凭据）。"""
        data = self.load()
        if not data:
            return False
        return bool(cookie_value(str(data.get("cookie_str") or ""), "sessionid"))

    def cookie_str(self) -> str:
        data = self.load() or {}
        return str(data.get("cookie_str") or "")

    def save(self, data: dict) -> dict:
        """保存会话（只保留已知字段），返回落盘内容。"""
        now = int(time.time())
        out = {k: str(data.get(k) or "") for k in _SAFE_FIELDS}
        out["saved_at"] = int(data.get("saved_at") or now)
        self._write(out)
        return out

    def clear(self) -> None:
        try:
            if os.path.exists(self.path):
                os.remove(self.path)
        except Exception:
            pass

    def _write(self, data: dict) -> None:
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except Exception:
            pass


def resolve_device_id(data_dir: str, cookie_str: str, session_device: str = "") -> str:
    """设备号：会话里的 → data_dir/device_id.json 缓存 → 按 sessionid 稳定派生。"""
    if session_device and str(session_device).isdigit():
        return str(session_device)
    cache_path = os.path.join(data_dir, DEVICE_CACHE_FILE)
    try:
        with open(cache_path, encoding="utf-8") as f:
            did = str((json.load(f) or {}).get("device_id") or "")
        if did.isdigit():
            return did
    except Exception:
        pass
    seed = cookie_value(cookie_str, "sessionid") or "anonymous"
    did = derive_device_id(seed)
    try:
        os.makedirs(data_dir, exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump({"device_id": did}, f, ensure_ascii=False)
    except Exception:
        pass
    return did


__all__ = [
    "SessionStore",
    "cookie_value",
    "derive_device_id",
    "resolve_device_id",
]

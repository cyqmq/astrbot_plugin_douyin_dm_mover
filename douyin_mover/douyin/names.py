"""昵称 / 群名解析（缓存优先，网络按需）。

数据来源（都是只读）：
- data_dir/friends_cache.json  好友列表缓存 {"friends": [{uid, nickname, remark_name, sec_uid}]}
- data_dir/groups_cache.json   群列表缓存 {"groups": [{group_id, name}]}
- im/user/info 批量接口        按 sec_uid 查昵称（带内存缓存）

解析不到就返回空串，由界面显示「未知用户 / 未知群」，绝不把 UID 当名字。
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable

from .user import UserInfoCache, fetch_user_info

_CACHE_TTL = 60.0


class NameResolver:
    def __init__(
        self,
        data_dir: str,
        http_provider: Callable[[], object | None],
        device_id_provider: Callable[[], str] | None = None,
        *,
        cache: UserInfoCache | None = None,
        network_timeout: float = 6.0,
        clock: Callable[[], float] = time.time,
    ):
        self._data_dir = data_dir
        self._http_provider = http_provider
        self._device_id_provider = device_id_provider or (lambda: "")
        self._cache = cache or UserInfoCache()
        self._network_timeout = float(network_timeout)
        self._clock = clock
        self._lock = threading.RLock()
        self._friends: dict[str, str] = {}
        self._groups: dict[str, str] = {}
        self._friends_loaded_at = 0.0
        self._groups_loaded_at = 0.0

    # ---- 缓存文件 ----
    def _load_json(self, name: str) -> dict:
        try:
            with open(os.path.join(self._data_dir, name), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _refresh_friends(self, force: bool = False) -> None:
        now = self._clock()
        if not force and self._friends and now - self._friends_loaded_at < _CACHE_TTL:
            return
        data = self._load_json("friends_cache.json")
        friends: dict[str, str] = {}
        for item in data.get("friends") or []:
            if not isinstance(item, dict):
                continue
            uid = str(item.get("uid") or item.get("user_id") or "")
            name = str(item.get("remark_name") or item.get("nickname") or item.get("nick_name") or "")
            if uid and name:
                friends[uid] = name
        self._friends = friends
        self._friends_loaded_at = now

    def _refresh_groups(self, force: bool = False) -> None:
        now = self._clock()
        if not force and self._groups and now - self._groups_loaded_at < _CACHE_TTL:
            return
        data = self._load_json("groups_cache.json")
        groups: dict[str, str] = {}
        for item in data.get("groups") or []:
            if not isinstance(item, dict):
                continue
            gid = str(item.get("group_id") or item.get("id") or "")
            name = str(item.get("name") or "")
            if gid and name:
                groups[gid] = name
        self._groups = groups
        self._groups_loaded_at = now

    def remember_friend(self, uid: str, name: str) -> None:
        if uid and name:
            with self._lock:
                self._friends[str(uid)] = str(name)

    def remember_group(self, group_id: str, name: str) -> None:
        if group_id and name:
            with self._lock:
                self._groups[str(group_id)] = str(name)

    # ---- 查询 ----
    def prefetch(self, sec_uids: list[str]) -> None:
        """批量补全昵称（一次网络请求，最多 50 个；失败忽略，下次再试）。"""
        need: list[str] = []
        for raw in sec_uids or []:
            sec_uid = str(raw or "")
            if not sec_uid or sec_uid in need:
                continue
            cached = self._cache.get(sec_uid)
            if cached and cached.get("nickname"):
                continue
            need.append(sec_uid)
        if not need:
            return
        try:
            http = self._http_provider()
        except Exception:
            http = None
        device_id = str(self._device_id_provider() or "")
        if http is None or not device_id.isdigit():
            return
        try:
            fetch_user_info(
                http,
                device_id,
                str(getattr(http, "guid", "") or ""),
                need[:50],
                self._cache,
                timeout=self._network_timeout,
            )
        except Exception:
            return

    def nickname(self, uid, sec_uid: str = "") -> str:
        uid_s = str(uid or "")
        if not uid_s:
            return ""
        with self._lock:
            self._refresh_friends()
            name = self._friends.get(uid_s, "")
        if name:
            return name
        if not sec_uid:
            return ""
        cached = self._cache.get(sec_uid)
        if cached and cached.get("nickname"):
            return str(cached["nickname"])
        http = None
        device_id = str(self._device_id_provider() or "")
        try:
            http = self._http_provider()
        except Exception:
            http = None
        if http is None or not device_id.isdigit():
            return ""
        try:
            profiles = fetch_user_info(
                http,
                device_id,
                str(getattr(http, "guid", "") or ""),
                [sec_uid],
                self._cache,
                timeout=self._network_timeout,
            )
        except Exception:
            return ""
        profile = profiles.get(sec_uid) or {}
        return str(profile.get("nickname") or "")

    def chat_name(self, chat_id: str, kind: str = "group") -> str:
        cid = str(chat_id or "")
        if not cid:
            return ""
        if kind == "private":
            return self.nickname(cid)
        with self._lock:
            self._refresh_groups()
            return self._groups.get(cid, "")


__all__ = ["NameResolver"]

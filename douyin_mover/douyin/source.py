"""抖音来源适配器：账号状态机 + 登录控制 + 接收编排（实现 ports.DouyinSource）。

账号状态：stopped → logging_in → online → reconnecting → needs_login。
- start(): 有已保存会话就启动接收；没有就停在 needs_login，等界面发起扫码。
- request_qr(): 在后台线程跑扫码登录，拿到二维码后返回；登录成功后保存会话并启动接收。
- submit_mfa(code): 把短信验证码（或账号密码）交给正在等待的登录流程。
- logout(): 停止接收并清除本地会话。
- recover_now(): 手动立即补拉（只记录不转发），返回补拉报告。
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from ..core.model import QrCodeInfo, RecoveryReport, SourceStatus
from ._log import logger
from .alemonjs import DouyinHttpPy, fetch_friend_list
from .auth import CodeWaiter, LoginFlow, friendly_login_error
from .converter import MessageConverter
from .detector import AuthFailureDetector
from .frontier import DESKTOP_PC_UA
from .group import fetch_group_list
from .names import NameResolver
from .receiver import Receiver
from .session import SessionStore, resolve_device_id

_QR_WAIT_SECONDS = 30.0


class DouyinSourceImpl:
    """DouyinSource 的默认实现。回调可能来自后台线程（见 Receiver 说明）。"""

    def __init__(
        self,
        data_dir: str,
        listener: Any = None,
        *,
        login_flow_factory: Callable[[int], Any] | None = None,
        receiver_factory: Callable[..., Any] | None = None,
        http_factory: Callable[[], Any] | None = None,
        client_factory: Callable[[Any, str], Any] | None = None,
        sync_factory: Callable[..., Any] | None = None,
        detector: AuthFailureDetector | None = None,
        login_timeout: float = 300.0,
        recover_enabled: bool = True,
        recover_conversations: int = 50,
        recover_messages: int = 50,
        heartbeat_interval: float = 15.0,
        watchdog_seconds: float = 1800.0,
        watchdog_interval: float = 30.0,
        ua: str = DESKTOP_PC_UA,
        clock: Callable[[], float] = time.time,
    ):
        self._data_dir = data_dir
        self._listener = listener
        self._login_flow_factory = login_flow_factory
        self._receiver_factory = receiver_factory
        self._http_factory = http_factory
        self._client_factory = client_factory
        self._sync_factory = sync_factory
        self._detector = detector
        self._login_timeout = float(login_timeout or 300.0)
        self._recover_enabled = bool(recover_enabled)
        self._recover_conversations = int(recover_conversations or 50)
        self._recover_messages = int(recover_messages or 50)
        self._heartbeat_interval = float(heartbeat_interval or 15.0)
        self._watchdog_seconds = float(watchdog_seconds or 0.0)
        self._watchdog_interval = float(watchdog_interval or 30.0)
        self._ua = ua or DESKTOP_PC_UA
        self._clock = clock

        self._lock = threading.RLock()
        self._session = SessionStore(data_dir)
        self._waiter = CodeWaiter(timeout=self._login_timeout)

        self._started = False
        self._state = "stopped"
        self._last_error = ""
        self._cookie_str = ""
        self._self_uid: int | None = None
        self._device_id = ""
        self._nickname = ""
        self._avatar = ""
        self._http: Any = None

        self._names = NameResolver(
            data_dir,
            http_provider=lambda: self._http,
            device_id_provider=lambda: self._device_id,
        )
        self._converter = MessageConverter(
            lambda: self._self_uid,
            self._names.nickname,
            self._names.chat_name,
        )

        self._receiver: Receiver | None = None
        self._suppress_receiver_state = False

        self._login_gen = 0
        self._login_thread: threading.Thread | None = None
        self._login_cancel = threading.Event()
        self._qr: QrCodeInfo | None = None
        self._qr_ready = threading.Event()

    # ------------------------------------------------------------------
    # 端口：绑定与生命周期
    # ------------------------------------------------------------------
    def bind(self, listener: Any) -> None:
        with self._lock:
            self._listener = listener

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
        data = self._session.load()
        if data and self._session.has_valid():
            with self._lock:
                self._apply_session_locked(data)
                self._state = "online"
                self._last_error = ""
            self._start_receiver()
        else:
            with self._lock:
                self._state = "needs_login"
                self._last_error = "还没有登录，请扫码登录"
        self._notify_status()

    def stop(self) -> None:
        with self._lock:
            self._started = False
            self._login_gen += 1
            self._login_cancel.set()
            self._waiter.cancel()
        self._stop_receiver()
        with self._lock:
            self._state = "stopped"
        self._notify_status()

    def status(self) -> SourceStatus:
        with self._lock:
            return self._status_locked()

    # ------------------------------------------------------------------
    # 端口：登录
    # ------------------------------------------------------------------
    def request_qr(self) -> QrCodeInfo:
        """开始（或继续）扫码登录；返回当前二维码信息。"""
        with self._lock:
            qr = self._qr
            alive = self._login_thread is not None and self._login_thread.is_alive()
            if (
                alive
                and qr is not None
                and qr.state in ("pending", "scanned")
                and (qr.expires_at == 0.0 or qr.expires_at > self._clock())
            ):
                return replace(qr)
            self._login_gen += 1
            gen = self._login_gen
            self._waiter.reset()
            self._qr = QrCodeInfo(state="pending", expires_at=0.0, detail="正在生成二维码")
            self._qr_ready = threading.Event()
            self._login_cancel = threading.Event()
            self._state = "logging_in"
            self._last_error = ""
        self._stop_receiver()
        thread = threading.Thread(
            target=self._login_thread_main,
            args=(gen,),
            name="douyin-mover-login",
            daemon=True,
        )
        with self._lock:
            if gen == self._login_gen:
                self._login_thread = thread
        self._notify_status()
        thread.start()
        self._qr_ready.wait(timeout=_QR_WAIT_SECONDS)
        with self._lock:
            if gen == self._login_gen and self._qr is not None:
                return replace(self._qr)
        return QrCodeInfo(state="failed", detail="登录没有成功，请重试")

    def submit_mfa(self, code: str) -> bool:
        ok = self._waiter.submit(code)
        if ok:
            self._notify_status()
        return ok

    def logout(self) -> None:
        with self._lock:
            self._login_gen += 1
            self._login_cancel.set()
            self._waiter.cancel()
        self._stop_receiver()
        with self._lock:
            self._session.clear()
            self._cookie_str = ""
            self._self_uid = None
            self._device_id = ""
            self._nickname = ""
            self._avatar = ""
            self._http = None
            self._qr = None
            self._state = "stopped"
            self._last_error = ""
        self._notify_status()

    # ------------------------------------------------------------------
    # 端口：补拉
    # ------------------------------------------------------------------
    def recover_now(self) -> RecoveryReport | None:
        with self._lock:
            recv = self._receiver
        if recv is None:
            return None
        return recv.recover_now()

    # ------------------------------------------------------------------
    # 端口扩展：重连 / 补拉设置热更新 / 状态快照 / 好友与群列表（只读）
    # ------------------------------------------------------------------
    def reconnect(self) -> bool:
        """重新连接抖音（不重载插件）：重新读取已保存会话并重启接收器。"""
        with self._lock:
            if not self._started:
                return False
        data = self._session.load()
        if not (data and self._session.has_valid()):
            with self._lock:
                self._state = "needs_login"
                self._last_error = "还没有登录，请扫码登录"
            self._notify_status()
            return False
        self._stop_receiver()
        with self._lock:
            if not self._started:
                return False
            self._apply_session_locked(data)
            self._state = "online"
            self._last_error = ""
        self._start_receiver()
        self._notify_status()
        return True

    def update_recovery_settings(
        self,
        *,
        enabled: bool | None = None,
        conversations: int | None = None,
        messages: int | None = None,
    ) -> None:
        """补拉设置热更新（改设置立即生效）：已有接收器时同步改掉它的设置。"""
        with self._lock:
            if enabled is not None:
                self._recover_enabled = bool(enabled)
            if conversations is not None:
                self._recover_conversations = max(1, int(conversations or 50))
            if messages is not None:
                self._recover_messages = max(1, int(messages or 50))
            recv = self._receiver
            values = (self._recover_enabled, self._recover_conversations, self._recover_messages)
        if recv is not None:
            try:
                recv.update_recovery_settings(
                    enabled=values[0],
                    conversations=values[1],
                    messages=values[2],
                )
            except Exception as exc:
                logger.debug("补拉设置热更新失败: %s", exc)

    def receiver_snapshot(self) -> dict[str, Any]:
        """接收器状态快照（没有接收器时返回空字典）。"""
        with self._lock:
            recv = self._receiver
        if recv is None:
            return {}
        try:
            snap = recv.snapshot()
        except Exception:
            return {}
        return dict(snap) if isinstance(snap, dict) else {}

    def friends(self) -> dict[str, Any]:
        """读取抖音好友列表（只读）；网络失败时退回上次缓存。"""
        cache_path = os.path.join(self._data_dir, "friends_cache.json")
        cached = _friend_rows(_load_cache(cache_path).get("friends"))
        with self._lock:
            http = self._http
        if http is None:
            if cached:
                return {
                    "ok": True,
                    "friends": cached,
                    "detail": "还没有登录抖音，显示的是上次的好友列表",
                }
            return {"ok": False, "friends": [], "detail": "还没有登录抖音，登录后才能读取好友"}
        try:
            raw = fetch_friend_list(http)
        except Exception as exc:
            logger.warning("读取抖音好友列表失败: %s", exc)
            if cached:
                return {
                    "ok": True,
                    "friends": cached,
                    "detail": "读取好友列表失败，显示的是上次的列表",
                }
            return {"ok": False, "friends": [], "detail": "读取好友列表失败，请稍后再试"}
        rows = _friend_rows(raw)
        _write_cache(cache_path, {"ts": self._clock(), "friends": rows})
        for row in rows:
            self._names.remember_friend(row["uid"], row.get("remark_name") or row.get("nickname") or "")
        return {"ok": True, "friends": rows}

    def groups(self) -> dict[str, Any]:
        """读取抖音群聊与成员（只读）；网络失败时退回上次缓存。"""
        cache_path = os.path.join(self._data_dir, "groups_cache.json")
        cached = _group_rows(_load_cache(cache_path).get("groups"))
        with self._lock:
            http = self._http
            device_id = self._device_id
        if http is None or not device_id:
            if cached:
                return {
                    "ok": True,
                    "groups": cached,
                    "detail": "还没有登录抖音，显示的是上次的群列表",
                }
            return {"ok": False, "groups": [], "detail": "还没有登录抖音，登录后才能读取群聊"}
        try:
            raw = fetch_group_list(http, device_id)
        except Exception as exc:
            logger.warning("读取抖音群列表失败: %s", exc)
            if cached:
                return {
                    "ok": True,
                    "groups": cached,
                    "detail": "读取群列表失败，显示的是上次的列表",
                }
            return {"ok": False, "groups": [], "detail": "读取群列表失败，请稍后再试"}

        groups: list[dict[str, Any]] = []
        sec_uids: list[str] = []
        for item in raw or []:
            if not isinstance(item, dict):
                continue
            gid = str(item.get("group_id") or "")
            if not gid:
                continue
            members: list[dict[str, Any]] = []
            for m in item.get("members") or []:
                if not isinstance(m, dict):
                    continue
                uid = str(m.get("uid") or "")
                if not uid:
                    continue
                sec_uid = str(m.get("sec_uid") or "")
                if sec_uid:
                    sec_uids.append(sec_uid)
                members.append(
                    {
                        "uid": uid,
                        "nickname": "",
                        "role": int(m.get("role") or 0),
                        "_sec_uid": sec_uid,
                    }
                )
            groups.append(
                {
                    "group_id": gid,
                    "name": str(item.get("name") or ""),
                    "member_count": len(members) or int(item.get("member_count") or 0),
                    "members": members,
                }
            )
        # 成员昵称：好友缓存优先；剩下的按 sec_uid 批量查一次
        self._names.prefetch(sec_uids)
        for group in groups:
            for member in group["members"]:
                sec_uid = str(member.pop("_sec_uid", "") or "")
                name = ""
                try:
                    name = self._names.nickname(member["uid"], sec_uid) or ""
                except Exception:
                    name = ""
                member["nickname"] = name
            if group["name"]:
                self._names.remember_group(group["group_id"], group["name"])
        _write_cache(
            cache_path,
            {
                "ts": self._clock(),
                "groups": [
                    {
                        "group_id": g["group_id"],
                        "name": g["name"],
                        "member_count": g["member_count"],
                        "members": g["members"],
                    }
                    for g in groups
                ],
            },
        )
        return {"ok": True, "groups": groups}

    # ------------------------------------------------------------------
    # 会话与接收
    # ------------------------------------------------------------------
    def _apply_session_locked(self, data: dict) -> None:
        self._cookie_str = str(data.get("cookie_str") or "")
        uid_raw = str(data.get("uid") or "")
        try:
            self._self_uid = int(uid_raw) if uid_raw.isdigit() else None
        except (TypeError, ValueError):
            self._self_uid = None
        self._device_id = resolve_device_id(
            self._data_dir, self._cookie_str, str(data.get("device_id") or "")
        )
        self._nickname = str(data.get("nickname") or "")
        self._avatar = str(data.get("avatar") or "")
        if self._http_factory is not None:
            self._http = self._http_factory()
        else:
            self._http = DouyinHttpPy(initial_cookies=self._cookie_str, user_agent=self._ua)
            if self._device_id.isdigit():
                self._http.set_device(
                    {"deviceId": self._device_id, "installId": self._device_id, "guid": ""}
                )

    def _start_receiver(self) -> None:
        with self._lock:
            if self._receiver is not None or not self._started:
                return
            recv = Receiver(
                cookie_str=self._cookie_str,
                device_id=self._device_id,
                data_dir=self._data_dir,
                converter=self._converter,
                on_message=self._on_message,
                on_report=self._on_report,
                on_state=self._on_receiver_state,
                receiver_factory=self._receiver_factory,
                http_factory=lambda: self._http,
                client_factory=self._client_factory,
                sync_factory=self._sync_factory,
                detector=self._detector,
                recover_enabled=self._recover_enabled,
                recover_conversations=self._recover_conversations,
                recover_messages=self._recover_messages,
                heartbeat_interval=self._heartbeat_interval,
                watchdog_seconds=self._watchdog_seconds,
                watchdog_interval=self._watchdog_interval,
                ua=self._ua,
                clock=self._clock,
            )
            self._receiver = recv
        recv.start()

    def _stop_receiver(self) -> None:
        with self._lock:
            recv = self._receiver
            self._receiver = None
            self._suppress_receiver_state = True
        if recv is not None:
            try:
                recv.stop()
            except Exception as exc:
                logger.debug("停止接收器异常: %s", exc)
        with self._lock:
            self._suppress_receiver_state = False

    # ------------------------------------------------------------------
    # 登录线程
    # ------------------------------------------------------------------
    def _make_login_flow(self, gen: int) -> Any:
        if self._login_flow_factory is not None:
            try:
                return self._login_flow_factory(gen)
            except TypeError:
                return self._login_flow_factory()
        return LoginFlow(
            self._data_dir,
            waiter=self._waiter,
            on_qr=lambda info: self._on_qr_info(info, gen),
            on_state=lambda state, detail: self._on_login_state(state, detail, gen),
            timeout=self._login_timeout,
        )

    def _login_thread_main(self, gen: int) -> None:
        try:
            flow = self._make_login_flow(gen)
            result = asyncio.run(flow.login())
        except Exception as exc:
            msg = friendly_login_error(exc)
            logger.warning("抖音登录没有成功: %s", exc)
            with self._lock:
                if gen == self._login_gen:
                    self._state = "needs_login"
                    self._last_error = msg
                    if self._qr is not None:
                        self._qr.state = "expired" if "过期" in msg else "failed"
                        self._qr.detail = msg
                    self._qr_ready.set()
            self._notify_status()
            return

        with self._lock:
            cancelled = gen != self._login_gen or self._login_cancel.is_set()
        if cancelled:
            return

        profile = result.profile if isinstance(getattr(result, "profile", None), dict) else {}
        data = {
            "cookie_str": str(getattr(result, "cookie_str", "") or ""),
            "uid": str(getattr(result, "uid", "") or ""),
            "sec_uid": str(getattr(result, "sec_uid", "") or profile.get("sec_uid") or ""),
            "device_id": str(getattr(result, "device_id", "") or ""),
            "nickname": str(profile.get("nickname") or ""),
            "avatar": str(profile.get("avatar") or ""),
            "saved_at": int(self._clock()),
        }
        if not data["cookie_str"]:
            with self._lock:
                if gen == self._login_gen:
                    self._state = "needs_login"
                    self._last_error = "登录没有拿到有效凭据，请重试"
                    if self._qr is not None:
                        self._qr.state = "failed"
                        self._qr.detail = self._last_error
                    self._qr_ready.set()
            self._notify_status()
            return

        self._session.save(data)
        with self._lock:
            if gen != self._login_gen:
                return
            self._apply_session_locked(data)
            if self._qr is not None:
                self._qr.state = "confirmed"
                self._qr.detail = "登录成功"
            self._state = "online"
            self._last_error = ""
            self._qr_ready.set()
        self._notify_status()
        self._start_receiver()

    def _on_qr_info(self, info: dict, gen: int) -> None:
        with self._lock:
            if gen != self._login_gen:
                return
            base64_text = str((info or {}).get("qrcodeBase64") or "").strip()
            url = str((info or {}).get("qrcodeIndexUrl") or "").strip()
            self._qr = QrCodeInfo(
                url=url,
                image_base64=base64_text,
                state="pending",
                expires_at=self._clock() + self._login_timeout,
                detail="等待扫码",
            )
            self._qr_ready.set()
        self._notify_status()

    def _on_login_state(self, state: str, detail: str, gen: int) -> None:
        changed = False
        with self._lock:
            if gen != self._login_gen:
                return
            qr = self._qr
            if qr is None:
                return
            new_state = state if state in ("pending", "scanned", "confirmed", "expired") else "pending"
            if qr.state != new_state or (detail and qr.detail != detail):
                qr.state = new_state
                if detail:
                    qr.detail = detail
                changed = True
            if new_state == "expired" and self._state == "logging_in":
                # 轮询自己会抛出过期错误并收尾，这里只更新二维码状态
                pass
        if changed:
            self._notify_status()

    # ------------------------------------------------------------------
    # 接收回调
    # ------------------------------------------------------------------
    def _on_message(self, msg: Any) -> None:
        listener = self._listener
        if listener is None:
            return
        try:
            listener.on_message(msg)
        except Exception as exc:
            logger.warning("on_message 回调异常: %s", exc)

    def _on_report(self, report: RecoveryReport) -> None:
        listener = self._listener
        if listener is None:
            return
        try:
            listener.on_recovered(report)
        except Exception as exc:
            logger.warning("on_recovered 回调异常: %s", exc)

    def _on_receiver_state(self, state: str, detail: str) -> None:
        with self._lock:
            if self._suppress_receiver_state:
                return
            if state == "online":
                self._state = "online"
                self._last_error = ""
            elif state == "reconnecting":
                self._state = "reconnecting"
            elif state == "needs_login":
                self._state = "needs_login"
                self._last_error = detail or "登录已失效，请重新扫码登录"
            elif state == "stopped":
                if self._state != "logging_in":
                    self._state = "stopped"
            else:
                return
        self._notify_status()

    # ------------------------------------------------------------------
    # 状态通知
    # ------------------------------------------------------------------
    def _status_locked(self) -> SourceStatus:
        connected_at = 0.0
        last_message_at = 0.0
        recv = self._receiver
        if recv is not None:
            try:
                snap = recv.snapshot()
                connected_at = float(snap.get("connected_at") or 0.0)
                last_message_at = float(snap.get("last_message_at") or 0.0)
            except Exception:
                pass
        return SourceStatus(
            state=self._state,
            nickname=self._nickname,
            avatar=self._avatar,
            last_error=self._last_error,
            mfa_waiting=self._waiter.waiting,
            mfa_mobile=self._waiter.mobile,
            connected_at=connected_at,
            last_message_at=last_message_at,
        )

    def _notify_status(self) -> None:
        listener = self._listener
        if listener is None:
            return
        try:
            status = self.status()
            listener.on_status(status)
        except Exception as exc:
            logger.debug("on_status 回调异常: %s", exc)


def _load_cache(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _write_cache(path: str, data: dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as exc:
        logger.debug("写缓存 %s 失败: %s", os.path.basename(path), exc)


def _friend_rows(items: Any) -> list[dict[str, str]]:
    """好友条目归一化：只留 uid / nickname / remark_name（不给界面露其它字段）。"""
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("uid") or item.get("user_id") or "")
        if not uid or uid in seen:
            continue
        seen.add(uid)
        rows.append(
            {
                "uid": uid,
                "nickname": str(item.get("nickname") or item.get("nick_name") or ""),
                "remark_name": str(item.get("remark_name") or ""),
            }
        )
    return rows


def _group_rows(items: Any) -> list[dict[str, Any]]:
    """群聊缓存归一化：{group_id, name, member_count, members:[{uid, nickname, role}]}。"""
    rows: list[dict[str, Any]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        gid = str(item.get("group_id") or "")
        if not gid:
            continue
        members: list[dict[str, Any]] = []
        for m in item.get("members") or []:
            if not isinstance(m, dict):
                continue
            uid = str(m.get("uid") or "")
            if not uid:
                continue
            members.append(
                {
                    "uid": uid,
                    "nickname": str(m.get("nickname") or ""),
                    "role": int(m.get("role") or 0),
                }
            )
        rows.append(
            {
                "group_id": gid,
                "name": str(item.get("name") or ""),
                "member_count": len(members) or int(item.get("member_count") or 0),
                "members": members,
            }
        )
    return rows


__all__ = ["DouyinSourceImpl"]

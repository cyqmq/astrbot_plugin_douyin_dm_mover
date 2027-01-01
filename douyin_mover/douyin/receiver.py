"""抖音接收编排：连接状态、检查点、断线补拉报告（只记录不转发）。

线程模型：
- 接收线程（douyin-mover-ws）：跑 FrontierReceiver.start_blocking()，断线自动重连；
- 同步线程（douyin-mover-sync）：首次连接建立位置记录 / 重连后补拉（只记录，不转发）；
- 看门狗线程（douyin-mover-watchdog）：长时间无数据判定僵死并强制重连；接收线程意外退出时拉起。

回调（on_message / on_report / on_state）可能来自上述后台线程，应用层需自行保证线程安全；
本模块保证调用回调时不持有内部锁。
"""
from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from typing import Any

from ..core.model import RECOVERY_REASONS, IncomingMessage, RecoveryReport
from ._log import logger
from .alemonjs import DouyinHttpPy
from .api import ImHttpClient
from .converter import MessageConverter
from .detector import AuthFailureDetector
from .frontier import DESKTOP_PC_UA, FrontierReceiver
from .session import cookie_value
from .sync import FrontierInboxSync

_CLOSE_CODE_RE = re.compile(r"status_code=(\d+)")
_RESTART_BACKOFF = 5.0


def _close_code(detail: str) -> int | None:
    m = _CLOSE_CODE_RE.search(detail or "")
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


class Receiver:
    """单次登录会话的接收器（每次登录/启动创建一个新实例）。"""

    def __init__(
        self,
        *,
        cookie_str: str,
        device_id: str,
        data_dir: str,
        converter: MessageConverter,
        on_message: Callable[[IncomingMessage], None] | None = None,
        on_report: Callable[[RecoveryReport], None] | None = None,
        on_state: Callable[[str, str], None] | None = None,
        receiver_factory: Callable[..., Any] | None = None,
        http_factory: Callable[[], Any] | None = None,
        client_factory: Callable[[Any, str], Any] | None = None,
        sync_factory: Callable[..., FrontierInboxSync] | None = None,
        detector: AuthFailureDetector | None = None,
        recover_enabled: bool = True,
        recover_conversations: int = 50,
        recover_messages: int = 50,
        heartbeat_interval: float = 15.0,
        watchdog_seconds: float = 1800.0,
        watchdog_interval: float = 30.0,
        ua: str = DESKTOP_PC_UA,
        clock: Callable[[], float] = time.time,
    ):
        self._cookie_str = str(cookie_str or "")
        self._device_id = str(device_id or "")
        self._data_dir = data_dir
        self._converter = converter
        self._on_message = on_message
        self._on_report = on_report
        self._on_state = on_state
        self._receiver_factory = receiver_factory
        self._http_factory = http_factory
        self._client_factory = client_factory
        self._sync_factory = sync_factory
        self._detector = detector or AuthFailureDetector()
        self._recover_enabled = bool(recover_enabled)
        self._recover_conversations = int(recover_conversations or 50)
        self._recover_messages = int(recover_messages or 50)
        self._heartbeat_interval = float(heartbeat_interval or 15.0)
        self._watchdog_seconds = float(watchdog_seconds or 0.0)
        self._watchdog_interval = float(watchdog_interval or 30.0)
        self._ua = ua or DESKTOP_PC_UA
        self._clock = clock

        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self._stop_watchdog = threading.Event()

        self._started = False
        self._stopped = True
        self._auth_expired = False
        self._connected = False
        self._has_opened = False
        self._needs_catch_up = False
        self._pending_reason = ""
        self._pending_gap_from = 0.0
        self._last_restart_ts = 0.0

        self._connected_at = 0.0
        self._disconnected_at = 0.0
        self._last_frame_ts = 0.0
        self._last_message_at = 0.0
        self._messages = 0
        self._reconnects = 0
        self._errors = 0

        self._receiver: Any = None
        self._thread: threading.Thread | None = None
        self._watchdog_thread: threading.Thread | None = None
        self._sync: FrontierInboxSync | None = None
        self._sync_thread: threading.Thread | None = None
        self._pending_sync: tuple[str, str] | None = None
        self._http: Any = None
        self._client: Any = None

    # ------------------------------------------------------------------
    # 回调（可能在任意线程）
    # ------------------------------------------------------------------
    def _emit_state(self, state: str, detail: str = "") -> None:
        if self._on_state is None:
            return
        try:
            self._on_state(state, detail)
        except Exception as exc:
            logger.debug("on_state 回调异常: %s", exc)

    def _emit_report(self, report: RecoveryReport) -> None:
        if self._on_report is None:
            return
        try:
            self._on_report(report)
        except Exception as exc:
            logger.debug("on_report 回调异常: %s", exc)

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def start(self) -> None:
        with self._lock:
            if self._started and not self._stopped:
                return
            self._started = True
            self._stopped = False
            self._auth_expired = False
            self._connected = False
            self._has_opened = False
            self._needs_catch_up = False
            self._pending_reason = ""
            self._pending_gap_from = 0.0
            self._stop_watchdog = threading.Event()
            if self._sync_factory is not None:
                self._sync = self._sync_factory(
                    self._data_dir,
                    recover_enabled=self._recover_enabled,
                    recover_conversations=self._recover_conversations,
                    recover_messages=self._recover_messages,
                    persist=True,
                )
            else:
                self._sync = FrontierInboxSync(
                    self._data_dir,
                    recover_enabled=self._recover_enabled,
                    recover_conversations=self._recover_conversations,
                    recover_messages=self._recover_messages,
                    persist=True,
                )
            recv = self._create_receiver()
            self._receiver = recv
            thread = threading.Thread(
                target=self._run_receiver, args=(recv,), name="douyin-mover-ws", daemon=True
            )
            self._thread = thread
            wd = threading.Thread(
                target=self._watchdog_loop, name="douyin-mover-watchdog", daemon=True
            )
            self._watchdog_thread = wd
        thread.start()
        wd.start()

    @staticmethod
    def _run_receiver(recv: Any) -> None:
        try:
            recv.start_blocking()
        except Exception as exc:  # 接收循环异常退出由看门狗兜底
            logger.warning("抖音接收线程退出: %s", exc)

    def _create_receiver(self) -> Any:
        kwargs = {
            "sessionid": cookie_value(self._cookie_str, "sessionid"),
            "device_id": self._device_id,
            "cookie_str": self._cookie_str,
            "ua": self._ua,
            "on_raw_message": self._on_raw_message,
            "on_status": self._on_status,
            "on_frame": self._on_frame,
            "auto_reconnect": True,
            "data_dir": self._data_dir,
            "heartbeat_interval": self._heartbeat_interval,
        }
        if self._receiver_factory is not None:
            return self._receiver_factory(**kwargs)
        return FrontierReceiver(**kwargs)

    def stop(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            self._connected = False
            recv = self._receiver
            thread = self._thread
            self._receiver = None
            self._thread = None
        self._stop_watchdog.set()
        if recv is not None:
            try:
                recv.stop()
            except Exception:
                pass
        current = threading.current_thread()
        if thread is not None and thread.is_alive() and thread is not current:
            thread.join(timeout=5.0)
        sync_thread = self._sync_thread
        if sync_thread is not None and sync_thread.is_alive() and sync_thread is not current:
            sync_thread.join(timeout=3.0)
        self._emit_state("stopped", "")

    # ------------------------------------------------------------------
    # 连接事件（接收线程）
    # ------------------------------------------------------------------
    def _on_frame(self) -> None:
        with self._lock:
            self._last_frame_ts = self._clock()

    def _on_raw_message(self, raw: dict) -> None:
        now = self._clock()
        with self._lock:
            self._last_frame_ts = now
            self._last_message_at = now
            self._messages += 1
            sync = self._sync
        if sync is not None:
            try:
                # 实时消息先推进检查点（跳过类型也推进，保持服务端游标语义）
                sync.advance_message(raw)
            except Exception:
                pass
        try:
            msg = self._converter.convert(raw)
        except Exception as exc:
            logger.warning("消息转换失败: %s", exc)
            return
        if msg is None or self._on_message is None:
            return
        try:
            self._on_message(msg)
        except Exception as exc:
            logger.warning("消息回调异常: %s", exc)

    def _on_status(self, kind: str, detail: str = "") -> None:
        kind = str(kind or "")
        detail = str(detail or "")
        now = self._clock()
        with self._lock:
            if self._stopped or self._auth_expired:
                return
        if kind in ("error", "close"):
            code = _close_code(detail)
            if (
                self._detector.check_close(code, detail)
                or self._detector.check_error(detail)
                or self._detector.check_text(detail)
            ):
                logger.warning("抖音连接判定为登录失效: %s %s", kind, detail)
                self._mark_needs_login()
                return

        if kind == "open":
            action = ""
            reason = ""
            with self._lock:
                self._has_opened = True
                self._connected = True
                self._connected_at = now
                self._last_frame_ts = now
                sync = self._sync
                needs_seed = bool(sync.needs_seed()) if sync is not None else False
                gap_from = self._disconnected_at
                if not gap_from and sync is not None:
                    try:
                        gap_from = float(sync.last_sync_ts() or 0.0)
                    except Exception:
                        gap_from = 0.0
                self._pending_gap_from = gap_from
                self._disconnected_at = 0.0
                if needs_seed:
                    action, reason = "seed", "first_connect"
                else:
                    action = "recover"
                    reason = self._pending_reason or "disconnect"
                    if reason not in RECOVERY_REASONS:
                        reason = "unknown"
                self._pending_reason = ""
                self._needs_catch_up = False
            self._emit_state("online", "")
            if action:
                self._request_sync(action, reason)
            return

        if kind == "reconnect":
            with self._lock:
                self._connected = False
                self._reconnects += 1
                self._needs_catch_up = True
                if not self._pending_reason:
                    self._pending_reason = "disconnect"
            self._emit_state("reconnecting", "连接断开，正在重连")
            return

        if kind == "close":
            code = _close_code(detail)
            with self._lock:
                self._connected = False
                self._disconnected_at = now
                self._needs_catch_up = True
                if self._pending_reason in ("", "disconnect") and code is not None:
                    self._pending_reason = "server_close"
                elif not self._pending_reason:
                    self._pending_reason = "disconnect"
            logger.warning("抖音连接断开: %s", detail)
            self._emit_state("reconnecting", "连接断开，正在重连")
            return

        if kind == "error":
            with self._lock:
                self._errors += 1
                if not self._pending_reason:
                    self._pending_reason = "disconnect"
            logger.warning("抖音连接出错: %s", detail)

    def _mark_needs_login(self) -> None:
        with self._lock:
            if self._auth_expired or self._stopped:
                return
            self._auth_expired = True
            self._connected = False
            recv = self._receiver
        if recv is not None:
            try:
                recv.auto_reconnect = False
            except Exception:
                pass
            try:
                recv.stop()
            except Exception:
                pass
        self._emit_state("needs_login", "登录已失效，请重新扫码登录")

    # ------------------------------------------------------------------
    # 检查点 / 补拉
    # ------------------------------------------------------------------
    def _client_or_none(self) -> Any:
        with self._lock:
            if self._stopped:
                return None
            if self._client is not None:
                return self._client
            try:
                if self._http is None:
                    if self._http_factory is not None:
                        self._http = self._http_factory()
                    else:
                        self._http = DouyinHttpPy(
                            initial_cookies=self._cookie_str, user_agent=self._ua
                        )
                        if self._device_id.isdigit():
                            self._http.set_device(
                                {
                                    "deviceId": self._device_id,
                                    "installId": self._device_id,
                                    "guid": "",
                                }
                            )
                http = self._http
                if self._client_factory is not None:
                    self._client = self._client_factory(http, self._device_id)
                else:
                    self._client = ImHttpClient(http, self._device_id, user_agent=self._ua)
            except Exception as exc:
                logger.warning("创建历史消息客户端失败: %s", exc)
                return None
            return self._client

    def _request_sync(self, action: str, reason: str) -> None:
        with self._lock:
            if self._stopped:
                return
            self._pending_sync = (action, reason)
            if self._sync_thread is not None and self._sync_thread.is_alive():
                return
            thread = threading.Thread(
                target=self._sync_loop, name="douyin-mover-sync", daemon=True
            )
            self._sync_thread = thread
        thread.start()

    def _sync_loop(self) -> None:
        while True:
            with self._lock:
                item = self._pending_sync
                self._pending_sync = None
                if item is None or self._stopped:
                    return
            try:
                with self._sync_lock:
                    self._run_sync(item[0], item[1])
            except Exception as exc:
                logger.warning("抖音同步任务异常: %s", exc)

    def _run_sync(self, action: str, reason: str) -> RecoveryReport | None:
        with self._lock:
            sync = self._sync
        client = self._client_or_none()
        if sync is None or client is None:
            return None
        now = self._clock()
        if action == "seed":
            try:
                result = sync.seed(client)
            except Exception as exc:
                report = RecoveryReport(
                    ts=now,
                    reason="first_connect",
                    conversations=0,
                    recovered=0,
                    note=f"建立位置记录失败：{exc}",
                    ok=False,
                )
                self._emit_report(report)
                return report
            if isinstance(result, dict) and result.get("skipped"):
                return self._run_recover(sync, client, "manual", now)
            threads = int((result or {}).get("threads") or 0)
            report = RecoveryReport(
                ts=now,
                reason="first_connect",
                gap_seconds=0.0,
                conversations=threads,
                recovered=0,
                note=f"已记录 {threads} 个会话的当前位置",
            )
            self._emit_report(report)
            return report
        return self._run_recover(sync, client, reason, now)

    def _run_recover(self, sync: Any, client: Any, reason: str, now: float) -> RecoveryReport:
        details: list[dict[str, Any]] = []
        converter = self._converter

        def on_batch(raws: list[dict[str, Any]], thread: dict[str, Any]) -> None:
            msgs: list[IncomingMessage] = []
            for raw in raws or []:
                try:
                    msg = converter.convert(raw, recovered=True)
                except Exception:
                    msg = None
                if msg is not None:
                    msgs.append(msg)
            if not msgs:
                return
            first = msgs[0]
            name = str((thread or {}).get("name") or "")
            if not name:
                name = first.source.chat_name or first.source.sender_name
            details.append(
                {
                    "chat_id": first.source.chat_id,
                    "chat_name": name,
                    "kind": first.source.kind,
                    "count": len(msgs),
                }
            )

        try:
            result = sync.recover(client, on_history_batch=on_batch)
        except Exception as exc:
            result = {"error": str(exc), "listed": 0, "threads": 0, "messages": 0}
        if not isinstance(result, dict):
            result = {}
        err = str(result.get("error") or "")
        listed = int(result.get("listed") or 0)
        recovered = sum(int(d.get("count") or 0) for d in details)
        with self._lock:
            if reason == "manual":
                gap_from = 0.0
            else:
                gap_from = self._pending_gap_from
                self._pending_gap_from = 0.0
        gap = max(0.0, now - gap_from) if gap_from else 0.0
        safe_reason = reason if reason in RECOVERY_REASONS else "unknown"
        if err:
            report = RecoveryReport(
                ts=now,
                reason=safe_reason,
                gap_seconds=gap,
                conversations=listed,
                recovered=0,
                note=f"补拉失败：{err}",
                ok=False,
            )
        else:
            conversations = len(details) if recovered else listed
            report = RecoveryReport(
                ts=now,
                reason=safe_reason,
                gap_seconds=gap,
                conversations=conversations,
                recovered=recovered,
                conversations_detail=details,
                note="" if (recovered or listed) else "没有需要检查的会话",
            )
        self._emit_report(report)
        return report

    def recover_now(self) -> RecoveryReport | None:
        """手动立即补拉（同步执行）；正在补拉/未启动时返回 None。"""
        with self._lock:
            if self._stopped or self._sync is None:
                return None
            sync = self._sync
        if not self._sync_lock.acquire(blocking=False):
            return None
        try:
            if sync.needs_seed():
                return self._run_sync("seed", "first_connect")
            return self._run_sync("recover", "manual")
        finally:
            self._sync_lock.release()

    def update_recovery_settings(
        self,
        *,
        enabled: bool | None = None,
        conversations: int | None = None,
        messages: int | None = None,
    ) -> None:
        """补拉设置热更新（改设置后立即生效）：同步改接收器与同步器上的设置。"""
        with self._lock:
            if enabled is not None:
                self._recover_enabled = bool(enabled)
            if conversations is not None:
                self._recover_conversations = max(1, min(50, int(conversations or 50)))
            if messages is not None:
                self._recover_messages = max(1, min(50, int(messages or 50)))
            sync = self._sync
            pairs = (
                ("recover_enabled", self._recover_enabled),
                ("recover_conversations", self._recover_conversations),
                ("recover_messages", self._recover_messages),
            )
        if sync is None:
            return
        for attr, value in pairs:
            try:
                setattr(sync, attr, value)
            except Exception:
                continue

    # ------------------------------------------------------------------
    # 看门狗
    # ------------------------------------------------------------------
    def _watchdog_loop(self) -> None:
        while not self._stop_watchdog.wait(self._watchdog_interval):
            try:
                self._watchdog_tick()
            except Exception as exc:
                logger.debug("看门狗异常: %s", exc)

    def _watchdog_tick(self) -> None:
        now = self._clock()
        with self._lock:
            if self._stopped or self._auth_expired:
                return
            connected = self._connected
            last = self._last_frame_ts
            thread = self._thread
        if (
            connected
            and self._watchdog_seconds > 0
            and last
            and (now - last) > self._watchdog_seconds
        ):
            logger.warning("抖音连接 %.0f 秒没有数据，判定僵死，强制重连", now - last)
            self._force_reconnect("heartbeat_timeout")
            return
        if not connected and thread is not None and not thread.is_alive():
            self._restart_after_crash()

    def _force_reconnect(self, reason: str) -> None:
        with self._lock:
            self._pending_reason = reason
            self._needs_catch_up = True
            recv = self._receiver
        if recv is None:
            return
        force = getattr(recv, "force_reconnect", None)
        try:
            if callable(force):
                force()
                return
            ws = getattr(recv, "ws", None)
            if ws is not None and hasattr(ws, "close"):
                ws.close()
            else:
                recv.stop()
        except Exception as exc:
            logger.warning("强制重连失败: %s", exc)

    def _restart_after_crash(self) -> None:
        now = self._clock()
        with self._lock:
            if self._stopped or self._auth_expired:
                return
            if now - self._last_restart_ts < _RESTART_BACKOFF:
                return
            self._last_restart_ts = now
            if not self._pending_reason:
                self._pending_reason = "disconnect"
            self._needs_catch_up = True
            self._connected = False
            old = self._receiver
            recv = self._create_receiver()
            self._receiver = recv
            thread = threading.Thread(
                target=self._run_receiver, args=(recv,), name="douyin-mover-ws", daemon=True
            )
            self._thread = thread
        if old is not None:
            try:
                old.stop()
            except Exception:
                pass
        thread.start()
        self._emit_state("reconnecting", "连接断开，正在重连")

    # ------------------------------------------------------------------
    # 状态
    # ------------------------------------------------------------------
    def state(self) -> str:
        """接收状态：stopped / connecting / receiving / reconnecting / needs_login。"""
        with self._lock:
            if not self._started or self._stopped:
                return "stopped"
            if self._auth_expired:
                return "needs_login"
            if self._connected:
                return "receiving"
            if self._has_opened or self._reconnects:
                return "reconnecting"
            return "connecting"

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self.state(),
                "connected": bool(self._connected),
                "auth_expired": bool(self._auth_expired),
                "connected_at": self._connected_at,
                "last_message_at": self._last_message_at,
                "last_frame_ts": self._last_frame_ts,
                "messages": self._messages,
                "reconnects": self._reconnects,
                "errors": self._errors,
            }


__all__ = ["Receiver"]

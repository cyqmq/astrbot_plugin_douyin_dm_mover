"""应用服务：把 2.0 各模块装配起来，对外提供控制面要用的操作（热应用配置、账号、规则、活动、日志）。

- 唯一的状态入口：插件生命周期（app/plugin.py）、控制台接口（app/api.py）、命令都调这里；
- 设置与规则存在数据目录的 JSON 文件里（app/config.py），保存后立即热应用，不用重载插件；
- 旧版 AstrBot 插件配置只作为旧数据转换的输入（启动时自动转换一次，接口可手动重跑）；
- 不依赖 AstrBot：装配真实来源 / 真实发送端由插件入口传入 context，测试可注入假来源 / 假去向。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from typing import Any

from ..core import policy
from ..core.model import (
    ACCOUNT_STATE_TEXT,
    RECEIVER_STATE_TEXT,
    RecoveryReport,
    RenderedMessage,
    Route,
)
from ..core.validate import validate_routes, validate_settings
from ..delivery.health import TargetHealth
from ..delivery.queue import DeliveryQueue
from ..delivery.sender import AstrBotQqSink
from ..delivery.worker import DeliveryWorker, error_text
from ..douyin.source import DouyinSourceImpl
from ..migrate import migrate_legacy as _migrate_legacy
from ..migrate import parse_target
from ..store import Store
from .activity import ActivityLog, recovery_detail
from .alert_gate import AlertGate
from .config import ConfigError, ConfigStore
from .dedupe import DedupeWindow
from .logs import LogRing
from .notify import AstrBotNotifier, target_text
from .pipeline import Pipeline

logger = logging.getLogger("douyin_mover.service")

__all__ = ["MoverService"]

_RECEIVER_STATE_OF_ACCOUNT = {
    "online": "receiving",
    "reconnecting": "reconnecting",
    "needs_login": "needs_login",
}


class _NullNotifier:
    """没有 AstrBot 上下文（测试）时的告警通道：什么都不发。"""

    def notify(self, text: str) -> bool:
        return False


class MoverService:
    """2.0 插件的装配与服务（一个数据目录一个实例）。"""

    def __init__(
        self,
        data_dir: str,
        *,
        context: Any = None,
        legacy_config: dict[str, Any] | None = None,
        schema_defaults: dict[str, Any] | None = None,
        source: Any = None,
        sink: Any = None,
        notifier: Any = None,
        submit: Callable[[Any], Any] | None = None,
        platform_name: Callable[[str], str] | None = None,
        clock: Callable[[], float] = time.time,
        poll_interval: float = 0.5,
        alert_cooldown: float = 300.0,
    ):
        self._data_dir = os.path.abspath(str(data_dir))
        os.makedirs(self._data_dir, exist_ok=True)
        self._context = context
        self._clock = clock
        self._legacy_config = dict(legacy_config) if isinstance(legacy_config, dict) else {}
        self._schema_defaults = dict(schema_defaults) if isinstance(schema_defaults, dict) else None
        self._platform_name_fn = platform_name
        self._lock = threading.RLock()
        self._started = False
        self._stopped = False
        self._migration_report = None

        # 0) 日志环形缓冲（尽早挂上，初始化期间的日志也能在控制台看到）
        self.logs = LogRing()
        self.logs.attach()

        # 1) 轻量转换层：旧配置看起来被用户改过时自动转换一次（只补缺失的 2.0 数据文件）
        self._auto_migrate()

        # 2) 规则与设置：数据目录 JSON 是 2.0 的唯一来源
        self.config = ConfigStore(self._data_dir, clock=clock)
        self._routes: list[Route] = self.config.load_routes()
        self._settings: dict[str, Any] = self.config.load_settings()
        self.logs.set_level(str(self._settings.get("log_level", "INFO") or "INFO"))

        # 3) 持久化与运行组件
        self.store = Store(os.path.join(self._data_dir, "state.db"))
        self.queue = DeliveryQueue(self.store, clock=clock)
        self.activity = ActivityLog(self.store, clock=clock)
        self.dedupe = DedupeWindow(
            self.store,
            lambda: self._settings.get("dedupe_window_seconds", 0),
            clock=clock,
        )
        if notifier is not None:
            self.notifier = notifier
        elif context is not None:
            self.notifier = AstrBotNotifier(
                context,
                target=lambda: str(self._settings.get("alert_target", "") or ""),
                submit=submit,
            )
        else:
            self.notifier = _NullNotifier()
        self.alert_gate = AlertGate(self.store, self.notifier, cooldown_seconds=alert_cooldown, clock=clock)
        self.health = TargetHealth()
        self.limiter = policy.RateLimiter(
            global_per_min=int(self._settings.get("rate_limit_global_per_min", 0) or 0),
            per_target_per_min=int(self._settings.get("rate_limit_per_target_per_min", 0) or 0),
        )
        if sink is not None:
            self.sink = sink
        else:
            self.sink = AstrBotQqSink(
                context,
                submit=submit,
                max_media_per_batch=lambda: int(self._settings.get("max_media_per_batch", 9) or 9),
            )
        self.worker: DeliveryWorker | None = None
        self.pipeline = Pipeline(
            self.queue,
            lambda: self._routes,
            max_length=lambda: int(self._settings.get("max_message_length", 1000) or 1000),
            dedupe=self.dedupe,
            activity=self.activity,
            notifier=self.notifier,
            alert_gate=self.alert_gate,
            platform_name=self.platform_name,
            on_enqueued=self._wake_worker,
            clock=clock,
        )
        self.worker = DeliveryWorker(
            self.queue,
            self.sink,
            limiter=self.limiter,
            health=self.health,
            settings=lambda: self._settings,
            on_result=self.pipeline.on_delivery_result,
            on_target_recovered=self.pipeline.on_target_recovered,
            poll_interval=poll_interval,
            clock=clock,
        )
        if source is not None:
            self.source = source
            bind = getattr(self.source, "bind", None)
            if callable(bind):
                bind(self.pipeline)
        else:
            self.source = DouyinSourceImpl(
                self._data_dir,
                self.pipeline,
                recover_enabled=bool(self._settings.get("recovery_enabled", True)),
                recover_conversations=int(self._settings.get("recovery_conversations", 50) or 50),
                recover_messages=int(self._settings.get("recovery_messages", 50) or 50),
                clock=clock,
            )
        self._apply_runtime_settings()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    @property
    def started(self) -> bool:
        return self._started

    def start(self) -> None:
        """启动投递线程与抖音接收（可重复调用）。"""
        with self._lock:
            if self._started or self._stopped:
                return
            self._started = True
        try:
            self.queue.requeue_stale(self._clock())
        except Exception:
            logger.warning("[douyin_mover] 恢复未完成任务失败", exc_info=True)
        worker = self.worker
        if worker is not None:
            worker.start()
        try:
            self.source.start()
        except Exception:
            logger.exception("[douyin_mover] 抖音来源启动失败")

    def stop(self) -> None:
        """停止接收与投递，关闭数据文件（可重复调用）。"""
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            self._started = False
        try:
            self.source.stop()
        except Exception:
            logger.warning("[douyin_mover] 停止抖音来源异常", exc_info=True)
        worker = self.worker
        if worker is not None:
            try:
                worker.stop()
            except Exception:
                logger.warning("[douyin_mover] 停止投递线程异常", exc_info=True)
        try:
            self.store.close()
        except Exception:
            logger.warning("[douyin_mover] 关闭数据文件异常", exc_info=True)
        self.logs.detach()

    # ------------------------------------------------------------------
    # 内部：转换 / 设置热应用
    # ------------------------------------------------------------------
    def _auto_migrate(self) -> None:
        legacy = self._legacy_config
        if not legacy:
            return
        if not _legacy_changed(legacy, self._schema_defaults):
            return
        try:
            self._migration_report = _migrate_legacy(self._data_dir, legacy, now=self._clock())
        except Exception:
            logger.exception("[douyin_mover] 自动转换旧配置失败，已跳过")

    def _apply_runtime_settings(self) -> None:
        """把设置热应用到各组件（限速、日志级别、补拉设置）。"""
        settings = self._settings
        now = self._clock()
        try:
            self.limiter.reconfigure(
                int(settings.get("rate_limit_global_per_min", 0) or 0),
                int(settings.get("rate_limit_per_target_per_min", 0) or 0),
                now,
            )
        except Exception:
            logger.warning("[douyin_mover] 应用限速设置失败", exc_info=True)
        self.logs.set_level(str(settings.get("log_level", "INFO") or "INFO"))
        update = getattr(self.source, "update_recovery_settings", None)
        if callable(update):
            try:
                update(
                    enabled=bool(settings.get("recovery_enabled", True)),
                    conversations=int(settings.get("recovery_conversations", 50) or 50),
                    messages=int(settings.get("recovery_messages", 50) or 50),
                )
            except Exception:
                logger.warning("[douyin_mover] 应用补拉设置失败", exc_info=True)

    def _wake_worker(self) -> None:
        worker = self.worker
        if worker is not None:
            worker.wake()

    def _reload_config(self) -> None:
        with self._lock:
            self._routes = self.config.load_routes()
            self._settings = self.config.load_settings()
        self._apply_runtime_settings()

    # ------------------------------------------------------------------
    # 平台
    # ------------------------------------------------------------------
    def _platforms_raw(self) -> list[Any]:
        fn = getattr(self.sink, "platforms", None)
        if not callable(fn):
            return []
        try:
            return list(fn() or [])
        except Exception:
            logger.warning("[douyin_mover] 读取平台列表失败", exc_info=True)
            return []

    def platform_name(self, adapter_id: str) -> str:
        aid = str(adapter_id or "")
        if not aid:
            return ""
        fn = self._platform_name_fn
        if callable(fn):
            try:
                return str(fn(aid) or "")
            except Exception:  # noqa: BLE001 - 平台名只是展示用
                return ""
        for info in self._platforms_raw():
            if str(getattr(info, "id", "")) == aid:
                return str(getattr(info, "name", "") or aid)
        return ""

    def platforms(self) -> dict[str, Any]:
        out = []
        for info in self._platforms_raw():
            out.append(
                {
                    "id": str(getattr(info, "id", "") or ""),
                    "name": str(getattr(info, "name", "") or ""),
                    "type": str(getattr(info, "type", "") or ""),
                }
            )
        return {"ok": True, "platforms": out}

    # ------------------------------------------------------------------
    # 状态
    # ------------------------------------------------------------------
    def _receiver_snapshot(self) -> dict[str, Any]:
        fn = getattr(self.source, "receiver_snapshot", None)
        if not callable(fn):
            return {}
        try:
            snap = fn()
        except Exception:  # noqa: BLE001 - 快照读不到按空处理
            return {}
        return snap if isinstance(snap, dict) else {}

    def status(self) -> dict[str, Any]:
        st = self.source.status()
        state = str(getattr(st, "state", "") or "stopped")
        if state not in ACCOUNT_STATE_TEXT:
            state = "stopped"
        recv = self._receiver_snapshot()
        recv_state = str(recv.get("state") or _RECEIVER_STATE_OF_ACCOUNT.get(state, "stopped"))
        if recv_state not in RECEIVER_STATE_TEXT:
            recv_state = "stopped"
        counts = self.queue.counts()
        return {
            "ok": True,
            "account": {
                "state": state,
                "state_text": ACCOUNT_STATE_TEXT.get(state, state),
                "nickname": str(getattr(st, "nickname", "") or ""),
                "avatar": str(getattr(st, "avatar", "") or ""),
                "last_error": str(getattr(st, "last_error", "") or ""),
                "mfa_waiting": bool(getattr(st, "mfa_waiting", False)),
                "mfa_mobile": str(getattr(st, "mfa_mobile", "") or ""),
            },
            "receiver": {
                "state": recv_state,
                "state_text": RECEIVER_STATE_TEXT.get(recv_state, recv_state),
                "connected_at": float(recv.get("connected_at") or getattr(st, "connected_at", 0.0) or 0.0),
                "last_message_at": float(
                    recv.get("last_message_at") or getattr(st, "last_message_at", 0.0) or 0.0
                ),
                "messages": _to_int(recv.get("messages")),
                "duplicates": int(self.activity.counter("duplicates")),
                "errors": _to_int(recv.get("errors")),
                "reconnects": _to_int(recv.get("reconnects")),
            },
            "queue": {
                "pending": _to_int(counts.get("pending")),
                "failed": _to_int(counts.get("failed")),
            },
            "counters": self.activity.counters(),
        }

    # ------------------------------------------------------------------
    # 账号
    # ------------------------------------------------------------------
    def request_qr(self) -> dict[str, Any]:
        qr = self.source.request_qr()
        data = {
            "url": str(getattr(qr, "url", "") or ""),
            "image_base64": str(getattr(qr, "image_base64", "") or ""),
            "state": str(getattr(qr, "state", "") or "pending"),
            "expires_at": float(getattr(qr, "expires_at", 0.0) or 0.0),
            "detail": str(getattr(qr, "detail", "") or ""),
        }
        if data["state"] == "failed":
            return {"ok": False, "detail": data["detail"] or "二维码没有生成成功，请重试", "qr": data}
        return {"ok": True, "detail": data["detail"] or "请用抖音 App 扫码登录", "qr": data}

    def submit_login(self, code: str) -> dict[str, Any]:
        text = str(code or "").strip()
        if not text:
            return {"ok": False, "detail": "请输入短信验证码"}
        ok = bool(self.source.submit_mfa(text))
        if ok:
            return {"ok": True, "detail": "验证码已提交，请稍等片刻"}
        return {"ok": False, "detail": "现在不需要验证码，请先获取二维码并扫码登录"}

    def logout(self) -> dict[str, Any]:
        self.source.logout()
        return {"ok": True, "detail": "已退出登录并清除本机登录信息"}

    def reconnect(self) -> dict[str, Any]:
        fn = getattr(self.source, "reconnect", None)
        if callable(fn):
            ok = bool(fn())
            if ok:
                return {"ok": True, "detail": "已重新连接抖音，正在恢复接收"}
            return {"ok": False, "detail": "无法重连：当前还没有登录，请先扫码登录"}
        self.source.stop()
        self.source.start()
        return {"ok": True, "detail": "已重新连接抖音，正在恢复接收"}

    def recover_now(self) -> dict[str, Any]:
        report = self.source.recover_now()
        if report is None:
            return {
                "ok": False,
                "detail": "现在不能补拉：还没有登录，或上一次补拉还没结束",
                "report": None,
            }
        if not isinstance(report, RecoveryReport):
            return {"ok": False, "detail": "补拉没有返回结果，请稍后再试", "report": None}
        return {"ok": True, "detail": report.summary(), "report": recovery_detail(report)}

    # ------------------------------------------------------------------
    # 规则
    # ------------------------------------------------------------------
    def rules(self) -> dict[str, Any]:
        return {"ok": True, "rules": [r.to_dict() for r in self._routes]}

    def save_rules(self, raw_routes: Any) -> dict[str, Any]:
        platform_ids = {str(getattr(p, "id", "") or "") for p in self._platforms_raw() if getattr(p, "id", "")}
        issues = validate_routes(raw_routes, platform_ids or None)
        if issues:
            return {"ok": False, "detail": "规则没有保存，请检查下面的问题", "issues": issues}
        try:
            saved = self.config.save_routes(raw_routes, platform_ids=platform_ids or None)
        except ConfigError as exc:
            return {"ok": False, "detail": "规则没有保存，请检查下面的问题", "issues": exc.issues}
        except Exception:
            logger.exception("[douyin_mover] 保存规则失败")
            return {"ok": False, "detail": "保存规则失败，请稍后再试", "issues": []}
        with self._lock:
            old = self._routes
            self._routes = saved
        old_keys = {policy.target_key(t) for r in old for t in r.targets}
        new_keys = {policy.target_key(t) for r in saved for t in r.targets}
        for key in old_keys - new_keys:
            self.limiter.forget_target(key)
        return {"ok": True, "detail": f"已保存 {len(saved)} 条规则，立即生效", "issues": []}

    # ------------------------------------------------------------------
    # 设置
    # ------------------------------------------------------------------
    def settings(self) -> dict[str, Any]:
        return {"ok": True, "settings": dict(self._settings)}

    def save_settings(self, patch: Any) -> dict[str, Any]:
        if not isinstance(patch, dict):
            return {"ok": False, "detail": "设置没有保存，请检查下面的问题", "issues": ["设置格式不正确"]}
        issues = validate_settings(patch)
        if issues:
            return {"ok": False, "detail": "设置没有保存，请检查下面的问题", "issues": issues}
        merged = dict(self._settings)
        merged.update(patch)
        try:
            saved = self.config.save_settings(merged)
        except ConfigError as exc:
            return {"ok": False, "detail": "设置没有保存，请检查下面的问题", "issues": exc.issues}
        except Exception:
            logger.exception("[douyin_mover] 保存设置失败")
            return {"ok": False, "detail": "保存设置失败，请稍后再试", "issues": []}
        with self._lock:
            self._settings = saved
        self._apply_runtime_settings()
        return {"ok": True, "detail": "设置已保存并立即生效"}

    # ------------------------------------------------------------------
    # 活动与日志
    # ------------------------------------------------------------------
    def activity_list(
        self,
        *,
        kind: Any = None,
        ok: Any = None,
        q: Any = None,
        limit: Any = 100,
    ) -> dict[str, Any]:
        try:
            size = max(1, min(int(limit or 100), 500))
        except (TypeError, ValueError):
            size = 100
        kind_text = str(kind or "").strip() or None
        events = self.activity.list(kind=kind_text, ok=_parse_bool(ok), q=str(q or ""), limit=size)
        return {"ok": True, "events": events}

    def log_lines(self, *, level: Any = None, q: Any = None, limit: Any = 200) -> dict[str, Any]:
        return {
            "ok": True,
            "lines": self.logs.snapshot(level=str(level or ""), q=str(q or ""), limit=limit),
        }

    # ------------------------------------------------------------------
    # 数据源（只读）
    # ------------------------------------------------------------------
    def friends(self) -> dict[str, Any]:
        fn = getattr(self.source, "friends", None)
        if not callable(fn):
            return {"ok": True, "friends": []}
        try:
            res = fn()
        except Exception:
            logger.exception("[douyin_mover] 读取好友列表失败")
            return {"ok": False, "detail": "读取好友列表失败，请稍后再试", "friends": []}
        return _normalize_list_result(res, "friends", "读取好友列表失败，请稍后再试")

    def groups(self) -> dict[str, Any]:
        fn = getattr(self.source, "groups", None)
        if not callable(fn):
            return {"ok": True, "groups": []}
        try:
            res = fn()
        except Exception:
            logger.exception("[douyin_mover] 读取群列表失败")
            return {"ok": False, "detail": "读取群列表失败，请稍后再试", "groups": []}
        return _normalize_list_result(res, "groups", "读取群列表失败，请稍后再试")

    # ------------------------------------------------------------------
    # 旧数据转换
    # ------------------------------------------------------------------
    def migrate_legacy(self) -> dict[str, Any]:
        try:
            report = _migrate_legacy(self._data_dir, self._legacy_config, now=self._clock())
        except Exception:
            logger.exception("[douyin_mover] 转换旧数据失败")
            return {"ok": False, "detail": "转换旧数据失败，请稍后再试", "report": None}
        self._migration_report = report
        self._reload_config()
        detail = str(report.reason or "").strip() or ("已转换旧数据" if report.migrated else "无需转换")
        return {"ok": True, "detail": detail, "report": report.to_dict()}

    # ------------------------------------------------------------------
    # 测试发送（/dyf test 命令用）
    # ------------------------------------------------------------------
    def send_test(self, raw_target: str) -> tuple[bool, str]:
        raw = str(raw_target or "").strip()
        if not raw:
            return False, "请告诉我要发到哪个 QQ 群或私聊，例如：/dyf test 123456"
        default_adapter = "aiocqhttp"
        for info in self._platforms_raw():
            pid = str(getattr(info, "id", "") or "")
            if pid:
                default_adapter = pid
                break
        target = parse_target(raw, default_adapter)
        if target is None:
            return (
                False,
                "目标格式不对：请填 QQ 群号，或写成「平台:群:群号」（例如 aiocqhttp:GroupMessage:123456）",
            )
        message = RenderedMessage(text="这是一条来自「抖音消息搬运」的测试消息，收到说明可以正常转发。")
        try:
            self.sink.send(target, message)
        except Exception as exc:  # noqa: BLE001 - 发送失败转为中文提示
            return False, f"发送失败：{error_text(exc)}"
        who = target_text(target, self.platform_name(target.adapter_id))
        return True, f"测试消息已发到 {who}，请到那边看看收到没有。"


# ----------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------
def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    return None


def _legacy_changed(legacy: dict[str, Any], defaults: dict[str, Any] | None) -> bool:
    """旧配置里是否有用户真正改过的内容（还是出厂默认值不算用户数据）。"""
    clean = {k: v for k, v in legacy.items() if not str(k).startswith("_")}
    if not clean:
        return False
    if not defaults:
        return True
    for key, value in clean.items():
        if key not in defaults:
            return True
        if value != defaults.get(key):
            return True
    return False


def _normalize_list_result(res: Any, key: str, fallback_detail: str) -> dict[str, Any]:
    data = res if isinstance(res, dict) else {}
    items = data.get(key)
    rows = [dict(x) for x in items if isinstance(x, dict)] if isinstance(items, list) else []
    out: dict[str, Any] = {"ok": bool(data.get("ok", True)), key: rows}
    detail = str(data.get("detail") or "").strip()
    if detail:
        out["detail"] = detail
    elif not out["ok"]:
        out["detail"] = fallback_detail
    return out

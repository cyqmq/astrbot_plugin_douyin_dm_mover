"""应用服务：把 2.0 各模块装配起来，对外提供控制面要用的操作（热应用配置、账号、规则、目标、模板、待处理、指标、日志）。

- 唯一的状态入口：插件生命周期（app/plugin.py）、控制台接口（app/api.py）、命令都调这里；
- 设置 / 规则 / 目标 / 模板存在数据目录的 JSON 文件里（app/config.py），保存后立即热应用，不用重载插件；
- 规则里的目标项引用「目标资源」（target_id + template_id）：加载规则时按 targets.json 解析成实际发送目标，
  草稿目标 / 已停用目标 / 不存在的目标不会发出去；
- 模板排版：每条「规则 + 目标」用规则指定的模板 → 目标的默认模板 → 内置默认模板；发送前按目标平台类型校验
  （QQ 官方机器人媒体数锁 1 等），有硬错误时回退内置默认模板，不影响正常转发；
- 旧版 AstrBot 插件配置只作为旧数据转换的输入（启动时自动转换一次，接口可手动重跑）；
- 不依赖 AstrBot：装配真实来源 / 真实发送端由插件入口传入 context，测试可注入假来源 / 假去向。
"""

from __future__ import annotations

import copy
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any

from ..core import policy
from ..core.defaults import normalize_settings
from ..core.model import (
    ACCOUNT_STATE_TEXT,
    ACTIVITY_KINDS,
    FAILURE_RETRYABLE,
    PENDING_TYPE_TEXT,
    RECEIVER_STATE_TEXT,
    RETRYABLE_FAILURES,
    IncomingMessage,
    RecoveryReport,
    RenderedMessage,
    Route,
    Source,
    TargetRef,
    TargetResource,
    Template,
    new_id,
    target_key_of,
)
from ..core.templates import (
    DEFAULT_TEMPLATE_ID,
    MAX_BUTTONS_PER_ROW,
    PLACEHOLDERS,
    PRESETS,
    preset_by_id,
    render_template,
    sample_message,
    split_issues,
    template_for_platform,
    template_from_preset,
    validate_template,
)
from ..core.validate import (
    validate_route_detail,
    validate_routes,
    validate_settings,
    validate_target,
)
from ..delivery.health import TargetHealth
from ..delivery.queue import DeliveryQueue
from ..delivery.sender import TEXT_PER_MESSAGE, AstrBotQqSink
from ..delivery.worker import DeliveryWorker, error_text
from ..douyin.source import DouyinSourceImpl
from ..migrate import migrate_legacy as _migrate_legacy
from ..migrate import parse_target, target_resource_id
from ..store import Store
from .activity import ActivityLog, day_key, recovery_detail
from .alert_gate import AlertGate
from .config import ConfigError, ConfigStore, resolve_route_targets, templates_map
from .dedupe import DedupeWindow
from .logs import LogRing
from .notify import AstrBotNotifier, target_text
from .pending import PendingStore, issue_to_dict
from .pipeline import Pipeline

logger = logging.getLogger("douyin_mover.service")

__all__ = ["MoverService"]

_RECEIVER_STATE_OF_ACCOUNT = {
    "online": "receiving",
    "reconnecting": "reconnecting",
    "needs_login": "needs_login",
}

# 指标口径（接口返回 definitions，界面直接拿来当说明文字）
_METRIC_DEFINITIONS: dict[str, str] = {
    "received": "实时收到的消息（不含断线补回）；收到 = 已跳过 + 已送达 + 部分成功 + 发送失败 + 媒体下载失败",
    "matched": "命中规则并生成发送任务的消息（= 收到 − 已跳过）",
    "forwarded": "所有目标都发送成功的消息",
    "partial": "部分目标成功、部分失败的消息",
    "failed": "所有目标都发送失败的消息（已忽略的也算在内；只统计当天新失败的，之前还没处理的「已放弃」在首页待处理里单独列出，不计入今日失败；媒体下载失败、登录失效等问题不算在这里，见首页「待处理事项」）",
    "media_failed": "媒体下载失败、没能发送的消息（单列，不算在「发送失败」里；处理进度见首页「待处理事项」，记录里可按「媒体失败」筛选）",
    "ignored": "已忽略的发送失败（仍算失败，不再提醒）",
    "abandoned": "此刻还没处理的「已放弃」发送失败（含今天以前失败的；在首页待处理里单独列出，不计入今日「发送失败」，这是此刻数量，不是今日累计）",
    "recovered": "断线补回的消息，只记录不转发（不计入收到）",
    "skipped": "未转发并跳过的消息（重复 + 没有规则命中 + 没有可发送内容）",
    "skipped_duplicate": "重复消息，已跳过",
    "skipped_no_rule": "没有规则命中，已跳过",
    "skipped_empty": "没有可发送的内容，已跳过",
    "retrying": "正在排队 / 等待自动重试的发送任务（此刻数量，不是今日累计）",
}
# 按天 / 累计落盘的原始计数名（「跳过」的合计与「已忽略 / 重试中」由这些派生）
_RAW_COUNTERS = (
    "received",
    "forwarded",
    "partial",
    "failed",
    "media_failed",
    "recovered",
    "duplicates",
    "skipped_no_rule",
    "skipped_empty",
)
_TEST_MESSAGE_TEXT = "这是一条来自「抖音消息搬运」的测试消息，收到说明可以正常转发。"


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

        # 2) 规则 / 设置 / 目标资源 / 模板：数据目录 JSON 是 2.0 的唯一来源
        self.config = ConfigStore(self._data_dir, clock=clock)
        self._targets: dict[str, TargetResource] = {t.id: t for t in self.config.load_targets()}
        self._templates: dict[str, Template] = templates_map(self.config.load_templates())
        self._routes: list[Route] = self.config.load_routes(self._targets)
        self._settings: dict[str, Any] = self.config.load_settings()
        self.logs.set_level(str(self._settings.get("log_level", "INFO") or "INFO"))

        # 3) 持久化与运行组件
        self.store = Store(os.path.join(self._data_dir, "state.db"))
        self.queue = DeliveryQueue(self.store, clock=clock)
        self.activity = ActivityLog(self.store, clock=clock)
        self.pending_store = PendingStore(self.store, clock=clock, on_add=self._on_issue_added)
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
                max_text_per_message=self._max_length,
            )
        self.worker: DeliveryWorker | None = None
        self.pipeline = Pipeline(
            self.queue,
            lambda: self._routes,
            max_length=lambda: int(self._settings.get("max_message_length", 1000) or 1000),
            render=self._render_for_target,
            dedupe=self.dedupe,
            activity=self.activity,
            notifier=self.notifier,
            alert_gate=self.alert_gate,
            platform_name=self.platform_name,
            target_label=self._target_label,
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
    # 内部：转换 / 设置热应用 / 模板渲染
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
            self._targets = {t.id: t for t in self.config.load_targets()}
            self._templates = templates_map(self.config.load_templates())
            self._routes = self.config.load_routes(self._targets)
            self._settings = self.config.load_settings()
        self._apply_runtime_settings()

    def _reresolve_routes(self) -> None:
        """目标资源变了以后重新解析规则里的目标（草稿 / 停用目标不会解析）。"""
        for route in self._routes:
            resolve_route_targets(route, self._targets)

    def _max_length(self) -> int:
        """每条 QQ 消息最多多少字（超出按换行拆成多条发送）；不超过单条安全线 3500 字。"""
        try:
            return max(1, min(TEXT_PER_MESSAGE, int(self._settings.get("max_message_length", 1000) or 1000)))
        except (TypeError, ValueError):
            return 1000

    def _max_media(self) -> int:
        try:
            return max(1, int(self._settings.get("max_media_per_batch", 9) or 9))
        except (TypeError, ValueError):
            return 9

    def _render_for_target(
        self, msg: IncomingMessage, target: TargetRef, template_id: str
    ) -> RenderedMessage | None:
        """按「这个目标在这条规则里用的模板」排版；模板有硬错误（按目标平台校验）时回退内置默认模板。"""
        max_length = self._max_length()
        max_media = self._max_media()
        tpl = self._templates.get(template_id) if template_id else None
        if tpl is None:
            tpl = self._templates.get(DEFAULT_TEMPLATE_ID)
        if tpl is None:
            tpl = templates_map([])[DEFAULT_TEMPLATE_ID]
        ptype = self._platform_types().get(target.adapter_id, "")
        used, errors = template_for_platform(
            tpl, platform_type=ptype, max_media=max_media, max_length=max_length
        )
        if errors:
            logger.warning(
                "[douyin_mover] 模板「%s」校验没通过（%s），这次改用默认模板发送",
                getattr(tpl, "name", "") or template_id,
                errors[0].get("message", ""),
            )
        return render_template(used, msg, max_length=max_length)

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

    def _platform_types(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for info in self._platforms_raw():
            pid = str(getattr(info, "id", "") or "")
            if pid:
                out[pid] = str(getattr(info, "type", "") or "")
        return out

    def _platforms_list(self) -> list[dict[str, str]]:
        return [
            {
                "id": str(getattr(info, "id", "") or ""),
                "name": str(getattr(info, "name", "") or ""),
                "type": str(getattr(info, "type", "") or ""),
            }
            for info in self._platforms_raw()
        ]

    def _default_adapter(self) -> str:
        for info in self._platforms_raw():
            pid = str(getattr(info, "id", "") or "")
            if pid:
                return pid
        return ""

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
        return {"ok": True, "platforms": self._platforms_list()}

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

    def _worker_snapshot(self) -> dict[str, Any]:
        worker = self.worker
        if worker is None:
            return {}
        try:
            snap = worker.snapshot()
        except Exception:  # noqa: BLE001 - 快照读不到按空处理
            return {}
        return snap if isinstance(snap, dict) else {}

    def _channels_snapshot(self, worker_snap: dict[str, Any]) -> list[dict[str, Any]]:
        """发送通道快照：各平台的可用性、最近成功发送时间、最近错误。"""
        pt = self._platform_types()
        raw_ch = worker_snap.get("channels")
        channels = raw_ch if isinstance(raw_ch, dict) else {}

        def item(pid: str, name: str, available: bool) -> dict[str, Any]:
            ch = channels.get(pid) if isinstance(channels.get(pid), dict) else {}
            ptype = pt.get(pid, "")
            return {
                "adapter_id": pid,
                "name": name or pid,
                "type": ptype,
                "available": bool(available),
                "official": ptype.lower().startswith("qq_official"),
                "last_success_at": _to_float(ch.get("last_success_at")),
                "last_error": str(ch.get("last_error") or ""),
                "last_error_at": _to_float(ch.get("last_error_at")),
                "sent": _to_int(ch.get("sent")),
                "failed": _to_int(ch.get("failed")),
            }

        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for info in self._platforms_raw():
            pid = str(getattr(info, "id", "") or "")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            out.append(item(pid, str(getattr(info, "name", "") or ""), True))
        for pid in channels:
            if str(pid) in seen:
                continue
            seen.add(str(pid))
            out.append(item(str(pid), self.platform_name(str(pid)), False))
        return out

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
        worker_snap = self._worker_snapshot()
        last_tick = _to_float(worker_snap.get("last_tick"))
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
                "ignored": self.queue.ignored_count(),
                "retrying": self.queue.retrying_count(),
            },
            "counters": self.activity.counters(),
            "metrics": self._metrics_snapshot(),
            "channels": self._channels_snapshot(worker_snap),
            "heartbeat": {
                "ts": last_tick if last_tick > 0 else float(self._clock()),
                "last_tick": last_tick,
                "worker_running": bool(worker_snap.get("running", False)),
            },
            "pending_count": len(self._pending_items()),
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

    def _normalize_inline_targets(self, items: list[Any]) -> list[TargetResource]:
        """兼容旧写法：规则目标直接写 adapter/kind/群号 时，自动生成（或复用）目标资源。

        新写法规则目标只存 {target_id, template_id}；这里把内嵌目标换成目标资源引用，
        返回这次新生成的目标（还没落盘，校验通过后一起保存）。
        """
        created: list[TargetResource] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            targets = item.get("targets")
            if not isinstance(targets, list):
                continue
            new_targets: list[Any] = []
            for t in targets:
                if not isinstance(t, dict):
                    new_targets.append(t)
                    continue
                if str(t.get("target_id") or "").strip() and not t.get("adapter_id"):
                    new_targets.append(
                        {
                            "target_id": str(t["target_id"]).strip(),
                            "template_id": str(t.get("template_id") or "").strip(),
                        }
                    )
                    continue
                adapter = str(t.get("adapter_id") or t.get("adapter") or "").strip()
                kind = str(t.get("kind") or "group").strip()
                value = str(t.get("target_id") or t.get("value") or "").strip()
                if not adapter or not value:
                    new_targets.append(t)  # 交给校验报错
                    continue
                res = next(
                    (x for x in self._targets.values() if (x.adapter, x.kind, x.value) == (adapter, kind, value)),
                    None,
                ) or next(
                    (x for x in created if (x.adapter, x.kind, x.value) == (adapter, kind, value)),
                    None,
                )
                if res is None:
                    res = TargetResource(
                        id=target_resource_id(adapter, kind, value),
                        adapter=adapter,
                        kind=kind,
                        value=value,
                        display_name=str(t.get("display_name") or "").strip(),
                    )
                    created.append(res)
                new_targets.append({"target_id": res.id, "template_id": str(t.get("template_id") or "").strip()})
            item["targets"] = new_targets
        return created

    def save_rules(self, raw_routes: Any, *, mode: str = "enable") -> dict[str, Any]:
        """保存规则（整体替换）。

        mode="enable"：规则引用的模板必须通过硬校验；mode="draft"：只存草稿，模板问题先不拦。
        """
        if not isinstance(raw_routes, list):
            return {"ok": False, "detail": "规则没有保存，请检查下面的问题", "issues": ["规则列表格式不正确"]}
        pt = self._platform_types()
        platform_ids = set(pt) or None
        items: list[Any] = []
        for r in raw_routes:
            if isinstance(r, Route):
                items.append(r.to_dict())
            elif isinstance(r, dict):
                items.append(copy.deepcopy(r))
            else:
                items.append(r)
        created = self._normalize_inline_targets(items)
        combined = dict(self._targets)
        for res in created:
            combined[res.id] = res
        mode_norm = "draft" if str(mode or "").lower() == "draft" else "enable"
        issues = validate_routes(
            items,
            platform_ids,
            targets=combined,
            templates=self._templates,
            platform_types=pt,
            mode=mode_norm,
        )
        if issues:
            return {"ok": False, "detail": "规则没有保存，请检查下面的问题", "issues": issues}
        # 兜底规则固定在最后（只在普通规则都没命中时才使用）；稳定排序，普通规则之间保持原有顺序
        items.sort(key=lambda r: bool(r.get("fallback")) if isinstance(r, dict) else bool(getattr(r, "fallback", False)))
        if created:
            try:
                saved_targets = self.config.save_targets(
                    list(self._targets.values()) + created, platform_ids=platform_ids, platform_types=pt
                )
            except ConfigError as exc:
                return {"ok": False, "detail": "规则没有保存，请检查下面的问题", "issues": exc.issues}
            with self._lock:
                self._targets = {t.id: t for t in saved_targets}
                combined = dict(self._targets)
        try:
            saved = self.config.save_routes(
                items,
                platform_ids=platform_ids,
                targets=combined,
                templates=self._templates,
                platform_types=pt,
                mode=mode_norm,
            )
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
    # 规则（单条保存 / 删除 / 排序 / 测试发送）
    # ------------------------------------------------------------------
    def _source_state(self) -> str:
        try:
            status = self.source.status()
        except Exception:  # noqa: BLE001 - 读不到状态按未登录处理
            return "stopped"
        return str(getattr(status, "state", "") or "stopped")

    @staticmethod
    def _error_result(errors: list[dict[str, str]], detail: str = "规则没有保存，请检查下面的问题") -> dict[str, Any]:
        return {
            "ok": False,
            "detail": detail,
            "issues": [str(e.get("message") or "") for e in errors],
            "errors": errors,
        }

    def save_rule(self, raw: Any, *, mode: str = "enable") -> dict[str, Any]:
        """新建或修改一条规则（单条保存）。

        - 没有 id = 新建；带 id 且已存在 = 修改；带 id 但不存在 = 新建（用这个 id）。
        - 只校验这一条规则；失败返回 errors: [{path, code, message}]（path 指向规则草稿里的字段）。
        - 停用的规则按草稿校验（模板问题先不拦）；兜底规则自动排在最后；兜底只能有一条。
        """
        if not isinstance(raw, dict):
            return self._error_result([{"path": "", "code": "invalid", "message": "规则格式不正确"}])
        pt = self._platform_types()
        platform_ids = set(pt) or None
        data = copy.deepcopy(raw)
        rid = str(data.get("id") or "").strip()
        if not rid:
            data["id"] = new_id("route")
        data["id"] = str(data["id"])
        data["name"] = str(data.get("name") or "").strip()
        data["enabled"] = bool(data.get("enabled", True))
        data["fallback"] = bool(data.get("fallback", False))
        created = self._normalize_inline_targets([data])
        combined = dict(self._targets)
        for res in created:
            combined[res.id] = res
        enabled = bool(data.get("enabled", True))
        mode_norm = "draft" if str(mode or "").lower() == "draft" or not enabled else "enable"
        errors = validate_route_detail(
            data,
            platform_ids=platform_ids,
            targets=combined,
            templates=self._templates,
            platform_types=pt,
            mode=mode_norm,
            other_routes=[r.to_dict() for r in self._routes if r.id != data["id"]],
        )
        if errors:
            return self._error_result(errors)
        if created:
            try:
                saved_targets = self.config.save_targets(
                    list(self._targets.values()) + created, platform_ids=platform_ids, platform_types=pt
                )
            except ConfigError as exc:
                return {"ok": False, "detail": "规则没有保存，请检查下面的问题", "issues": exc.issues, "errors": []}
            with self._lock:
                self._targets = {t.id: t for t in saved_targets}
                combined = dict(self._targets)
        items: list[dict[str, Any]] = [r.to_dict() for r in self._routes]
        is_new = True
        for i, item in enumerate(items):
            if str(item.get("id") or "") == data["id"]:
                items[i] = data
                is_new = False
                break
        if is_new:
            items.append(data)
        # 兜底规则固定在最后（稳定排序，普通规则之间保持原有顺序）
        items.sort(key=lambda r: bool(r.get("fallback")) if isinstance(r, dict) else False)
        try:
            saved = self.config.save_routes(
                items,
                platform_ids=platform_ids,
                targets=combined,
                templates=self._templates,
                platform_types=pt,
                mode=mode_norm,
                validate=False,
            )
        except ConfigError as exc:
            return {"ok": False, "detail": "规则没有保存，请检查下面的问题", "issues": exc.issues, "errors": []}
        except Exception:
            logger.exception("[douyin_mover] 保存规则失败")
            return {"ok": False, "detail": "保存规则失败，请稍后再试", "issues": [], "errors": []}
        with self._lock:
            old = self._routes
            self._routes = saved
        old_keys = {policy.target_key(t) for r in old for t in r.targets}
        new_keys = {policy.target_key(t) for r in saved for t in r.targets}
        for key in old_keys - new_keys:
            self.limiter.forget_target(key)
        saved_rule = next((r.to_dict() for r in saved if r.id == data["id"]), None)
        detail = "新规则已保存，立即生效" if is_new else "规则已保存，立即生效"
        if data["fallback"]:
            detail += "（兜底规则固定排在最后）"
        elif not enabled:
            detail = "规则已保存（当前是停用状态，不会转发）"
        return {
            "ok": True,
            "detail": detail,
            "rule": saved_rule,
            "rules": [r.to_dict() for r in saved],
            "issues": [],
            "errors": [],
        }

    def delete_rule(self, rule_id: Any) -> dict[str, Any]:
        """删除一条规则。"""
        rid = str(rule_id or "").strip()
        if not rid:
            return {"ok": False, "detail": "请告诉我要删除哪条规则", "issues": ["缺少规则编号"]}
        if not any(r.id == rid for r in self._routes):
            return {"ok": False, "detail": "找不到这条规则（可能已经删除）", "issues": ["找不到这条规则（可能已经删除）"]}
        pt = self._platform_types()
        items = [r.to_dict() for r in self._routes if r.id != rid]
        try:
            saved = self.config.save_routes(
                items,
                platform_ids=set(pt) or None,
                targets=self._targets,
                templates=self._templates,
                platform_types=pt,
                mode="enable",
                validate=False,
            )
        except Exception:
            logger.exception("[douyin_mover] 删除规则失败")
            return {"ok": False, "detail": "删除规则失败，请稍后再试", "issues": []}
        with self._lock:
            old = self._routes
            self._routes = saved
        old_keys = {policy.target_key(t) for r in old for t in r.targets}
        new_keys = {policy.target_key(t) for r in saved for t in r.targets}
        for key in old_keys - new_keys:
            self.limiter.forget_target(key)
        return {"ok": True, "detail": "规则已删除", "rules": [r.to_dict() for r in saved]}

    def reorder_rules(self, ids: Any) -> dict[str, Any]:
        """按 ids 的顺序重排规则；兜底规则必须在最后（否则拒绝）。"""
        if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
            return {"ok": False, "detail": "规则顺序没有保存", "issues": ["规则顺序格式不正确"]}
        cur = [r.id for r in self._routes]
        if len(ids) != len(cur) or sorted(ids) != sorted(cur):
            return {"ok": False, "detail": "规则列表已经变了，请刷新后再调整顺序", "issues": ["规则列表已经变了，请刷新后再调整顺序"]}
        by_id = {r.id: r for r in self._routes}
        ordered = [by_id[i] for i in ids]
        fb_pos = [i for i, r in enumerate(ordered) if r.fallback]
        if fb_pos and fb_pos[-1] != len(ordered) - 1:
            return {"ok": False, "detail": "兜底规则必须排在最后", "issues": ["兜底规则必须排在最后，不能移到其它规则前面"]}
        if ids == cur:
            return {"ok": True, "detail": "规则顺序没有变化", "rules": [r.to_dict() for r in ordered]}
        pt = self._platform_types()
        try:
            saved = self.config.save_routes(
                [r.to_dict() for r in ordered],
                platform_ids=set(pt) or None,
                targets=self._targets,
                templates=self._templates,
                platform_types=pt,
                mode="enable",
                validate=False,
            )
        except Exception:
            logger.exception("[douyin_mover] 调整规则顺序失败")
            return {"ok": False, "detail": "规则顺序没有保存，请稍后再试", "issues": []}
        with self._lock:
            self._routes = saved
        return {"ok": True, "detail": "规则顺序已保存，立即生效", "rules": [r.to_dict() for r in saved]}

    def test_rule(self, rule_id: Any, target_id: Any = "") -> dict[str, Any]:
        """按规则给它的目标发测试消息（未登录抖音时不真发；只发这条规则当前能发出去的目标）。"""
        rid = str(rule_id or "").strip()
        rule = next((r for r in self._routes if r.id == rid), None)
        if rule is None:
            return {"ok": False, "detail": "找不到这条规则（可能已经删除）"}
        if self._source_state() != "online":
            return {"ok": False, "detail": "还没有登录抖音，登录后才能测试发送"}
        refs = list(rule.target_refs)
        tid = str(target_id or "").strip()
        if tid:
            refs = [t for t in refs if t.target_id == tid]
            if not refs:
                return {"ok": False, "detail": "这条规则里没有这个目标"}
        resolved: list[TargetRef] = []
        seen: set[str] = set()
        for ref in refs:
            res = self._targets.get(ref.target_id)
            if res is None or res.is_draft() or not res.enabled:
                continue
            tref = res.ref()
            key = target_key_of(tref)
            if key in seen:
                continue
            seen.add(key)
            resolved.append(tref)
        if not resolved:
            return {"ok": False, "detail": "这条规则现在没有能发送的目标（目标不存在、未填完或已停用），请先改好规则再测试"}
        text = f"这是一条来自「抖音消息搬运」的测试消息（规则「{rule.name}」），收到说明可以正常转发。"
        sent = 0
        failures: list[str] = []
        for tref in resolved:
            try:
                self.sink.send(tref, RenderedMessage(text=text))
                sent += 1
            except Exception as exc:  # noqa: BLE001 - 发送失败转为中文提示
                failures.append(f"{self._target_label(tref)}：{error_text(exc)}")
        if failures:
            detail = f"已发到 {sent} 个目标，{len(failures)} 个失败：" + "；".join(failures)
            return {"ok": False, "detail": detail, "sent": sent, "failed": len(failures)}
        names = "、".join(self._target_label(t) for t in resolved)
        return {"ok": True, "detail": f"测试消息已发到 {names}，请到那边看看收到没有。", "sent": sent, "failed": 0}

    # ------------------------------------------------------------------
    # 目标资源
    # ------------------------------------------------------------------
    def _target_label(self, target: TargetRef) -> str:
        for res in self._targets.values():
            if res.adapter == target.adapter_id and res.kind == target.kind and res.value == target.target_id:
                if res.display_name:
                    return res.display_name
                break
        return target_text(target, self.platform_name(target.adapter_id))

    def _target_dict(self, res: TargetResource) -> dict[str, Any]:
        pt = self._platform_types()
        d = res.to_dict()
        d["adapter_mismatch"] = bool(pt) and res.adapter not in pt
        d["adapter_name"] = self.platform_name(res.adapter)
        d["adapter_type"] = pt.get(res.adapter, "")
        d["in_use"] = sum(1 for r in self._routes for t in r.target_refs if t.target_id == res.id)
        if res.is_draft():
            d["label"] = res.display_name or "未命名目标"
        else:
            d["label"] = res.display_name or target_text(res.ref(), self.platform_name(res.adapter))
        return d

    def targets(self) -> dict[str, Any]:
        return {
            "ok": True,
            "targets": [self._target_dict(res) for res in self._targets.values()],
            "default_adapter": self._default_adapter(),
            "platforms": self._platforms_list(),
        }

    def save_target(self, raw: Any) -> dict[str, Any]:
        if not isinstance(raw, dict):
            return {"ok": False, "detail": "目标没有保存，请检查下面的问题", "issues": ["目标格式不正确"]}
        pt = self._platform_types()
        platform_ids = set(pt) or None
        data = dict(raw)
        tid = str(data.get("id") or "").strip()
        existing = self._targets.get(tid) if tid else None
        if not data.get("adapter") and data.get("adapter_id"):
            data["adapter"] = data.get("adapter_id")
        data.setdefault("adapter", existing.adapter if existing else (self._default_adapter() or ""))
        data.setdefault("kind", existing.kind if existing else "group")
        res = TargetResource.from_dict(data)
        res.id = tid or res.id
        res.draft = bool(data.get("draft", False)) or not str(data.get("value") or "").strip()
        if existing is not None:
            res.last_test_at = existing.last_test_at
            res.last_test_ok = existing.last_test_ok
        if res.default_template_id and res.default_template_id not in self._templates:
            return {
                "ok": False,
                "detail": "目标没有保存，请检查下面的问题",
                "issues": [f"目标「{res.display_name or res.value or res.id}」的默认模板不存在"],
            }
        if not res.is_draft():
            for other in self._targets.values():
                if other.id == res.id or other.is_draft():
                    continue
                if (other.adapter, other.kind, other.value) == (res.adapter, res.kind, res.value):
                    name = other.display_name or other.value
                    return {
                        "ok": False,
                        "detail": f"这个群/QQ 已经有目标「{name}」了，直接用它就行",
                        "issues": [f"目标「{name}」已存在（同一个平台、类型和编号）"],
                    }
        issues = validate_target(res, platform_ids=platform_ids, platform_types=pt)
        if issues:
            return {"ok": False, "detail": "目标没有保存，请检查下面的问题", "issues": issues}
        custom = [t for t in self._targets.values() if t.id != res.id] + [res]
        try:
            saved = self.config.save_targets(custom, platform_ids=platform_ids, platform_types=pt)
        except ConfigError as exc:
            return {"ok": False, "detail": "目标没有保存，请检查下面的问题", "issues": exc.issues}
        except Exception:
            logger.exception("[douyin_mover] 保存目标失败")
            return {"ok": False, "detail": "保存目标失败，请稍后再试", "issues": []}
        with self._lock:
            self._targets = {t.id: t for t in saved}
            self._reresolve_routes()
        detail = "草稿目标已保存（还没填完，不能用在规则里）" if res.is_draft() else "目标已保存"
        return {"ok": True, "detail": detail, "target": self._target_dict(res), "issues": []}

    def delete_target(self, target_id: Any) -> dict[str, Any]:
        tid = str(target_id or "").strip()
        res = self._targets.get(tid)
        if res is None:
            return {"ok": False, "detail": "找不到这个目标（可能已经删除）"}
        used = [r.name for r in self._routes if any(t.target_id == tid for t in r.target_refs)]
        if used:
            shown = "、".join(used[:3]) + ("…" if len(used) > 3 else "")
            return {"ok": False, "detail": f"还有 {len(used)} 条规则在用这个目标（{shown}），请先在规则里移除"}
        pt = self._platform_types()
        custom = [t for t in self._targets.values() if t.id != tid]
        try:
            saved = self.config.save_targets(custom, platform_ids=set(pt) or None, platform_types=pt)
        except ConfigError as exc:
            return {"ok": False, "detail": "目标没有删除，请检查下面的问题", "issues": exc.issues}
        except Exception:
            logger.exception("[douyin_mover] 删除目标失败")
            return {"ok": False, "detail": "删除目标失败，请稍后再试"}
        with self._lock:
            self._targets = {t.id: t for t in saved}
            self._reresolve_routes()
        return {"ok": True, "detail": "目标已删除"}

    def test_target(self, target_id: Any) -> dict[str, Any]:
        """按目标资源走一遍测试发送，并记下最近测试时间与结果。"""
        tid = str(target_id or "").strip()
        res = self._targets.get(tid)
        if res is None:
            return {"ok": False, "detail": "找不到这个目标（可能已经删除）"}
        if res.is_draft():
            return {"ok": False, "detail": "这个目标还没填完（缺少群号或 QQ 号），先补全再测试"}
        target = res.ref()
        ok = True
        detail = ""
        try:
            self.sink.send(target, RenderedMessage(text=_TEST_MESSAGE_TEXT))
        except Exception as exc:  # noqa: BLE001 - 发送失败转为中文提示
            ok = False
            detail = f"发送失败：{error_text(exc)}"
        res.last_test_at = float(self._clock())
        res.last_test_ok = ok
        pt = self._platform_types()
        try:
            self.config.save_targets(list(self._targets.values()), platform_ids=set(pt) or None, platform_types=pt)
        except Exception:
            logger.warning("[douyin_mover] 记录目标测试结果失败", exc_info=True)
        if ok:
            detail = f"测试消息已发到 {self._target_label(target)}，请到那边看看收到没有。"
        return {"ok": ok, "detail": detail, "target": self._target_dict(res)}

    # ------------------------------------------------------------------
    # 模板
    # ------------------------------------------------------------------
    def _template_list(self) -> list[Template]:
        out: list[Template] = []
        default = self._templates.get(DEFAULT_TEMPLATE_ID)
        if default is not None:
            out.append(default)
        out.extend(t for t in self._templates.values() if t.id != DEFAULT_TEMPLATE_ID)
        return out

    def _template_limits(self) -> dict[str, Any]:
        return {
            "max_media": self._max_media(),
            "official_max_media": 1,
            "max_buttons_per_row": MAX_BUTTONS_PER_ROW,
            "max_length": self._max_length(),
        }

    def templates(self) -> dict[str, Any]:
        return {
            "ok": True,
            "templates": [t.to_dict() for t in self._template_list()],
            "presets": copy.deepcopy(PRESETS),
            "placeholders": [{"name": k, "label": v} for k, v in PLACEHOLDERS.items()],
            "limits": self._template_limits(),
        }

    def save_template(self, raw: Any) -> dict[str, Any]:
        """保存一个模板（新建或修改）；硬错误不保存（带积木定位），软警告允许保存。"""
        if not isinstance(raw, dict):
            return {
                "ok": False,
                "detail": "模板没有保存，请先修正标红的问题",
                "issues": [
                    {"path": "", "block_id": "", "severity": "error", "code": "invalid", "message": "模板格式不正确"}
                ],
            }
        tid = str(raw.get("id") or "").strip()
        if tid == DEFAULT_TEMPLATE_ID:
            return {
                "ok": False,
                "detail": "内置默认模板不能修改，请复制一份再改",
                "issues": [
                    {
                        "path": "",
                        "block_id": "",
                        "severity": "error",
                        "code": "builtin",
                        "message": "内置默认模板不能修改，请复制一份再改",
                    }
                ],
            }
        existing = self._templates.get(tid) if tid else None
        now = float(self._clock())
        preset_id = str(raw.get("preset") or "").strip()
        if not tid and preset_id and raw.get("blocks") is None:
            tpl = template_from_preset(preset_id, name=str(raw.get("name") or ""))
            if tpl is None:
                return {"ok": False, "detail": "找不到这个预设", "issues": []}
        else:
            tpl = Template.from_dict(raw)
            tpl.id = tid or tpl.id
            tpl.builtin = False
            tpl.created_at = existing.created_at if existing is not None else (tpl.created_at or now)
            tpl.updated_at = now
        if existing is not None:
            tpl.created_at = existing.created_at
        # platform_type 可选：按「QQ 官方机器人」保存时媒体数锁 1（和实际发送时的上限一致），不写进模板本身
        ptype = str(raw.get("platform_type") or "").strip()
        max_media = 1 if ptype.lower().startswith("qq_official") else self._max_media()
        issues = validate_template(tpl, platform_type=ptype, max_media=max_media, max_length=self._max_length())
        errors, warnings = split_issues(issues)
        if errors:
            return {"ok": False, "detail": "模板没有保存，请先修正标红的问题", "issues": issues, "warnings": warnings}
        custom = [t for t in self._templates.values() if t.id not in (DEFAULT_TEMPLATE_ID, tpl.id)] + [tpl]
        try:
            saved = self.config.save_templates(custom)
        except ConfigError as exc:
            return {"ok": False, "detail": "模板没有保存，请先修正标红的问题", "issues": exc.problems, "warnings": warnings}
        except Exception:
            logger.exception("[douyin_mover] 保存模板失败")
            return {"ok": False, "detail": "保存模板失败，请稍后再试", "issues": [], "warnings": warnings}
        with self._lock:
            self._templates = templates_map(saved)
        detail = "模板已保存" if not warnings else "模板已保存（有提示项，可以继续使用）"
        return {"ok": True, "detail": detail, "template": tpl.to_dict(), "issues": [], "warnings": warnings}

    def delete_template(self, template_id: Any) -> dict[str, Any]:
        tid = str(template_id or "").strip()
        if tid == DEFAULT_TEMPLATE_ID:
            return {"ok": False, "detail": "内置默认模板不能删除"}
        if tid not in self._templates:
            return {"ok": False, "detail": "找不到这个模板（可能已经删除）"}
        used = [f"规则「{r.name}」" for r in self._routes if any(t.template_id == tid for t in r.target_refs)]
        used += [
            f"目标「{t.display_name or t.value or t.id}」"
            for t in self._targets.values()
            if t.default_template_id == tid
        ]
        if used:
            shown = "、".join(used[:3]) + ("…" if len(used) > 3 else "")
            return {"ok": False, "detail": f"还有 {len(used)} 处在用这个模板（{shown}），请先改掉再删"}
        custom = [t for t in self._templates.values() if t.id not in (DEFAULT_TEMPLATE_ID, tid)]
        try:
            saved = self.config.save_templates(custom)
        except ConfigError as exc:
            return {"ok": False, "detail": "模板没有删除，请检查下面的问题", "issues": exc.problems}
        except Exception:
            logger.exception("[douyin_mover] 删除模板失败")
            return {"ok": False, "detail": "删除模板失败，请稍后再试"}
        with self._lock:
            self._templates = templates_map(saved)
        return {"ok": True, "detail": "模板已删除"}

    def preview_template(self, raw: Any = None, *, sample: Any = None) -> dict[str, Any]:
        """模板预览：用示例消息渲染，返回渲染结果与校验问题（和实际发送走同一套渲染）。"""
        data = dict(raw) if isinstance(raw, dict) else {}
        if data.get("blocks") is None:
            tid = str(data.get("template_id") or data.get("id") or "").strip()
            if tid and tid in self._templates:
                tpl = self._templates[tid]
                data = {**data, "blocks": tpl.blocks, "name": data.get("name") or tpl.name}
            elif str(data.get("preset") or "").strip():
                preset = preset_by_id(str(data["preset"]))
                if preset is not None:
                    data = {**data, "blocks": copy.deepcopy(preset["blocks"]), "name": data.get("name") or preset["name"]}
        ptype = str(data.get("platform_type") or "")
        official = ptype.lower().startswith("qq_official")
        max_media = 1 if official else self._max_media()
        max_length = self._max_length()
        issues = validate_template(
            data, platform_type=ptype, max_media=max_media, max_length=max_length, require_name=False
        )
        errors, warnings = split_issues(issues)
        msg = _sample_from(sample) if isinstance(sample, dict) else sample_message()
        if errors:
            used: Any = self._templates.get(DEFAULT_TEMPLATE_ID)
            if used is None:
                used = template_from_preset("group_card") or data
        else:
            used = data
        rendered = render_template(used, msg, max_length=max_length)
        text = rendered.text if rendered is not None else ""
        media = [asdict(m) for m in (rendered.media if rendered is not None else [])]
        return {
            "ok": True,
            "issues": issues,
            "errors": errors,
            "warnings": warnings,
            "rendered": {
                "text": text,
                "lines": text.split("\n") if text else [],
                "media": media,
                "empty": rendered is None,
            },
            "max_length": max_length,
            "max_media": max_media,
            "fallback": bool(errors),
        }

    # ------------------------------------------------------------------
    # 待处理事项
    # ------------------------------------------------------------------
    def _job_item(self, job: Any, *, retrying: bool = False) -> dict[str, Any]:
        kind = str(job.failure_kind or "") or FAILURE_RETRYABLE
        retryable = kind in RETRYABLE_FAILURES
        label = self._target_label(job.target)
        ignored = bool(getattr(job, "ignored", False))
        if ignored:
            status, status_text, actions = "ignored", "已忽略", []
        elif retrying:
            status, status_text, actions = "retrying", "正在自动重试", []
        else:
            status = "failed"
            status_text = "已放弃"
            actions = ["retry", "ignore"] if retryable else ["ignore"]
        error = str(job.last_error or "")
        return {
            "id": f"job:{job.id}",
            "job_id": job.id,
            "type": "send_failed",
            "type_text": PENDING_TYPE_TEXT.get("send_failed", "发送失败"),
            "status": status,
            "status_text": status_text,
            "summary": f"发送到 {label} 失败：{error}" if error else f"发送到 {label} 失败",
            "message_id": job.message_id,
            "route_id": job.route_id,
            "target": policy.target_key(job.target),
            "target_text": label,
            "error": error,
            "attempts": int(job.attempts or 0),
            "failure_kind": kind,
            "retryable": bool(retryable and not retrying and not ignored),
            "ignorable": bool(not ignored),
            "next_retry_at": float(job.next_at or 0.0) if retrying else 0.0,
            "created_at": float(job.created_at or 0.0),
            "updated_at": float(job.ignored_at or 0.0) if ignored else float(job.created_at or 0.0),
            "actions": actions,
            "detail": {
                "job_id": job.id,
                "message_id": job.message_id,
                "route_id": job.route_id,
                "target": policy.target_key(job.target),
                "error": error,
                "attempts": int(job.attempts or 0),
                "failure_kind": kind,
            },
        }

    @staticmethod
    def _issue_retryable(issue: Any) -> bool:
        """媒体下载失败的问题如果能找到对应的发送任务，就可以重新拉取媒体再发一次。"""
        if str(getattr(issue, "type", "") or "") != "media_download_failed":
            return False
        detail = getattr(issue, "detail", None)
        return isinstance(detail, dict) and bool(str(detail.get("job_id") or "").strip())

    def _label_for_key(self, key: str) -> str:
        """目标键（平台:类型:编号）→ 目标显示名；找不到资源时退回平台 / 群聊编号。"""
        parts = str(key or "").split(":")
        if len(parts) != 3 or not parts[0] or not parts[2]:
            return ""
        try:
            ref = TargetRef(adapter_id=parts[0], kind=parts[1], target_id=parts[2])
            return self._target_label(ref)
        except Exception:  # noqa: BLE001 - 叫法取不到不影响记录
            return ""

    def _on_issue_added(self, issue: Any) -> None:
        """新写入待处理问题时的回调：媒体下载失败写一条活动记录并计入「媒体下载失败」指标。"""
        if str(getattr(issue, "type", "") or "") != "media_download_failed":
            return
        detail = dict(getattr(issue, "detail", None) or {})
        target_key = str(detail.get("target") or "")
        target_name = self._label_for_key(target_key)
        text = str(getattr(issue, "summary", "") or "")
        summary = f"媒体下载失败（{target_name}）：{text}" if target_name else f"媒体下载失败：{text}"
        data: dict[str, Any] = {"issue_id": str(getattr(issue, "id", "") or ""), "type": "media_download_failed", "summary": text}
        for key in ("message_id", "target", "url", "media_index", "error", "source", "chat_name", "job_id"):
            if key in detail and detail[key] not in ("", None):
                data[key] = detail[key]
        if not data.get("error"):
            data["error"] = text
        ts = getattr(issue, "created_at", None)
        try:
            self.activity.add_counter("media_failed", 1, ts=ts)
            self.activity.record("media_failed", False, summary, data, ts=ts)
        except Exception:  # 活动记录失败不影响问题入库
            logger.warning("[douyin_mover] 记录媒体下载失败活动失败", exc_info=True)

    def _issue_item(self, issue: Any) -> dict[str, Any]:
        d = issue_to_dict(issue)
        retryable = issue.status == "open" and self._issue_retryable(issue)
        actions: list[str] = []
        if issue.status == "open":
            actions = ["retry", "ignore"] if retryable else ["ignore"]
        d.update(
            {
                "retryable": retryable,
                "ignorable": issue.status == "open",
                "next_retry_at": 0.0,
                "actions": actions,
                "status_text": {"open": "待处理", "ignored": "已忽略", "resolved": "已处理"}.get(issue.status, issue.status),
            }
        )
        return d

    def _pending_items(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        st = None
        state = ""
        try:
            st = self.source.status()
            state = str(getattr(st, "state", "") or "")
        except Exception:  # noqa: BLE001 - 读不到账号状态时按「未登录失效」处理，不影响其它待处理项
            state = ""
            st = None
        if state == "needs_login":
            last_error = str(getattr(st, "last_error", "") or "")
            now = float(self._clock())
            items.append(
                {
                    "id": "login",
                    "type": "login_expired",
                    "type_text": PENDING_TYPE_TEXT.get("login_expired", "抖音登录失效"),
                    "status": "open",
                    "status_text": "需要重新扫码",
                    "summary": "抖音登录已失效，需要重新扫码登录",
                    "detail": {"last_error": last_error},
                    "retryable": False,
                    "ignorable": False,
                    "next_retry_at": 0.0,
                    "actions": ["relogin"],
                    "created_at": now,
                    "updated_at": now,
                }
            )
        for job in self.queue.retrying_jobs():
            items.append(self._job_item(job, retrying=True))
        for job in self.queue.failed_jobs(include_ignored=False):
            items.append(self._job_item(job))
        for issue in self.pending_store.list_open():
            items.append(self._issue_item(issue))
        return items

    def pending(self) -> dict[str, Any]:
        items = self._pending_items()
        return {"ok": True, "items": items, "count": len(items)}

    def _job_item_by_id(self, job_id: str) -> dict[str, Any] | None:
        job = self.queue.get(job_id)
        if job is None:
            return None
        if job.status == "pending":
            return self._job_item(job, retrying=True)
        return self._job_item(job)

    def retry_pending(self, item_id: Any) -> dict[str, Any]:
        """立即重试一条失败的发送任务：复用同一个任务、幂等键和已保存的本地内容，不重新下载。"""
        iid = str(item_id or "").strip()
        if not iid.startswith("job:"):
            if iid == "login":
                return {"ok": False, "detail": "登录失效需要重新扫码登录，不能重试", "item": None, "changed": False}
            issue = self.pending_store.get(iid)
            if issue is not None:
                if self._issue_retryable(issue):
                    job_id = str(issue.detail.get("job_id") or "").strip()
                    job = self.queue.get(job_id)
                    if job is None:
                        self.pending_store.resolve(iid, now=self._clock())
                        return {
                            "ok": False,
                            "detail": "对应的发送任务已经不在了（可能已经发出），这条问题已标为已处理",
                            "item": None,
                            "changed": True,
                        }
                    updated, changed = self.queue.requeue_failed(job_id, now=self._clock())
                    if updated is not None and changed:
                        self.pending_store.resolve(iid, now=self._clock())
                        self.health.record_success(policy.target_key(updated.target))
                        self._wake_worker()
                        self.activity.record(
                            "state",
                            True,
                            f"已重新拉取媒体并重新加入队列（{self._target_label(updated.target)}）",
                            {"job_id": updated.id, "message_id": updated.message_id, "target": policy.target_key(updated.target)},
                        )
                        return {
                            "ok": True,
                            "detail": "已重新拉取媒体并重新加入发送队列，马上重试",
                            "item": self._job_item_by_id(job_id),
                            "changed": True,
                        }
                    return {"ok": True, "detail": "这条任务已经不在队列里了", "item": None, "changed": False}
                return {"ok": False, "detail": "这类问题没有立即重试，请处理后忽略", "item": self._issue_item(issue), "changed": False}
            return {"ok": False, "detail": "找不到这条待处理事项（可能已经处理）", "item": None, "changed": False}
        job_id = iid[4:]
        job = self.queue.get(job_id)
        if job is None:
            return {"ok": True, "detail": "这条任务已经不在队列里（可能已经发送成功）", "item": None, "changed": False}
        if job.ignored:
            return {"ok": True, "detail": "这条已经忽略，不会再重试", "item": self._job_item(job), "changed": False}
        if job.status == "pending":
            return {"ok": True, "detail": "已经在发送队列里了", "item": self._job_item(job, retrying=True), "changed": False}
        if job.status == "sending":
            return {"ok": True, "detail": "正在发送中，请稍等", "item": None, "changed": False}
        if job.status != "failed":
            return {"ok": True, "detail": "这条任务已经处理过了", "item": None, "changed": False}
        kind = str(job.failure_kind or "") or FAILURE_RETRYABLE
        if kind not in RETRYABLE_FAILURES:
            return {
                "ok": False,
                "detail": "这种失败重试也没用，请检查原因后忽略",
                "item": self._job_item(job),
                "changed": False,
            }
        updated, changed = self.queue.requeue_failed(job_id, now=self._clock())
        if updated is None:
            return {"ok": True, "detail": "这条任务已经不在队列里（可能已经发送成功）", "item": None, "changed": False}
        if changed:
            # 手动重试是用户明确要求马上再发：清掉这个目标的冷却，避免刚重试又被冷却拦住
            self.health.record_success(policy.target_key(updated.target))
            self._wake_worker()
            self.activity.record(
                "state",
                True,
                f"已把发送失败重新加入队列（{self._target_label(updated.target)}）",
                {"job_id": job.id, "message_id": job.message_id, "target": policy.target_key(job.target)},
            )
        item = self._job_item_by_id(job_id)
        return {
            "ok": True,
            "detail": "已重新加入发送队列，马上重试" if changed else "已经在发送队列里了",
            "item": item,
            "changed": changed,
        }

    def ignore_pending(self, item_id: Any) -> dict[str, Any]:
        """忽略一条待处理事项：不再出现在待处理里；发送失败仍计入「发送失败」，单列「已忽略」。"""
        iid = str(item_id or "").strip()
        if iid == "login":
            return {"ok": False, "detail": "登录失效需要重新扫码登录，不能忽略", "item": None, "changed": False}
        if iid.startswith("job:"):
            job_id = iid[4:]
            job = self.queue.get(job_id)
            if job is None:
                return {"ok": True, "detail": "这条任务已经不在队列里（可能已经发送成功）", "item": None, "changed": False}
            updated, changed = self.queue.ignore_failed(job_id, now=self._clock())
            if updated is None:
                return {"ok": True, "detail": "这条任务已经不在队列里（可能已经发送成功）", "item": None, "changed": False}
            if changed:
                label = self._target_label(updated.target)
                self.activity.record(
                    "ignored",
                    True,
                    f"已忽略发送失败（{label}）：{updated.last_error}",
                    {
                        "job_id": updated.id,
                        "message_id": updated.message_id,
                        "route_id": updated.route_id,
                        "target": policy.target_key(updated.target),
                        "error": updated.last_error,
                    },
                )
            return {
                "ok": True,
                "detail": "已忽略，不再出现在待处理里" if changed else "这条已经忽略过了",
                "item": self._job_item(updated),
                "changed": changed,
            }
        issue = self.pending_store.get(iid)
        if issue is not None:
            updated_issue, changed = self.pending_store.ignore(iid, now=self._clock())
            if changed and updated_issue is not None:
                self.activity.record(
                    "ignored",
                    True,
                    f"已忽略{PENDING_TYPE_TEXT.get(updated_issue.type, '问题')}：{updated_issue.summary}",
                    {"issue_id": updated_issue.id, "type": updated_issue.type, "summary": updated_issue.summary},
                )
            return {
                "ok": True,
                "detail": "已忽略" if changed else "这条已经忽略过了",
                "item": self._issue_item(updated_issue) if updated_issue is not None else None,
                "changed": changed,
            }
        return {"ok": False, "detail": "找不到这条待处理事项（可能已经处理）", "item": None, "changed": False}

    def restore_pending(self, item_id: Any) -> dict[str, Any]:
        """撤销忽略：把已忽略的发送失败 / 问题重新放回待处理。"""
        iid = str(item_id or "").strip()
        if iid == "login":
            return {"ok": False, "detail": "登录失效不能撤销忽略，请重新扫码登录", "item": None, "changed": False}
        if iid.startswith("job:"):
            job_id = iid[4:]
            updated, changed = self.queue.unignore_failed(job_id, now=self._clock())
            if updated is None:
                return {"ok": False, "detail": "找不到这条发送失败（可能已经清理）", "item": None, "changed": False}
            if changed:
                self.activity.record(
                    "state",
                    True,
                    f"已撤销忽略（{self._target_label(updated.target)}）",
                    {"job_id": updated.id, "message_id": updated.message_id, "target": policy.target_key(updated.target)},
                )
            return {
                "ok": True,
                "detail": "已撤销忽略，重新出现在待处理里" if changed else "这条没有被忽略",
                "item": self._job_item(updated),
                "changed": changed,
            }
        issue = self.pending_store.get(iid)
        if issue is not None:
            updated_issue, changed = self.pending_store.restore(iid, now=self._clock())
            if changed and updated_issue is not None:
                self.activity.record(
                    "state",
                    True,
                    f"已撤销忽略：{PENDING_TYPE_TEXT.get(updated_issue.type, '问题')}（{updated_issue.summary}）",
                    {"issue_id": updated_issue.id, "type": updated_issue.type},
                )
            return {
                "ok": True,
                "detail": "已撤销忽略，重新出现在待处理里" if changed else "这条没有被忽略",
                "item": self._issue_item(updated_issue) if updated_issue is not None else None,
                "changed": changed,
            }
        return {"ok": False, "detail": "找不到这条记录（可能已经清理）", "item": None, "changed": False}

    def retry_all_pending(self) -> dict[str, Any]:
        """批量重试 / 重新拉取：把可重试 / 不确定的失败和能重新拉取的媒体问题放回队列，不能重试的跳过。"""
        now = float(self._clock())
        retried = 0
        skipped = 0
        media_retried = 0
        # 先处理能重新拉取的媒体下载失败（它们对应的任务可能同时是失败任务，先处理避免重复入队）
        for issue in self.pending_store.list_open(limit=500):
            if not self._issue_retryable(issue):
                continue
            job_id = str(issue.detail.get("job_id") or "").strip()
            job = self.queue.get(job_id)
            if job is None:
                self.pending_store.resolve(issue.id, now=now)
                continue
            if job.ignored:
                continue
            if job.status == "failed":
                updated, changed = self.queue.requeue_failed(job_id, now=now)
                if not changed:
                    continue
                self.pending_store.resolve(issue.id, now=now)
                retried += 1
                media_retried += 1
                if updated is not None:
                    self.health.record_success(policy.target_key(updated.target))
            elif job.status == "pending":
                # 任务已经在队列里了，只把问题标为已处理
                self.pending_store.resolve(issue.id, now=now)
        for job in self.queue.failed_jobs(include_ignored=False, limit=500):
            kind = str(job.failure_kind or "") or FAILURE_RETRYABLE
            if kind not in RETRYABLE_FAILURES:
                skipped += 1
                continue
            updated, changed = self.queue.requeue_failed(job.id, now=now)
            if changed:
                retried += 1
                if updated is not None:
                    self.health.record_success(policy.target_key(updated.target))
        if retried:
            self._wake_worker()
            note = f"已把 {retried} 条发送失败重新加入队列"
            if media_retried:
                note += f"（其中 {media_retried} 条重新拉取媒体）"
            detail_data: dict[str, Any] = {"retried": retried}
            if media_retried:
                detail_data["media_retried"] = media_retried
            self.activity.record("state", True, note, detail_data)
            detail = f"已把 {retried} 条失败重新加入发送队列"
            if media_retried:
                detail += f"（其中 {media_retried} 条重新拉取媒体）"
            if skipped:
                detail += f"；另有 {skipped} 条重试也没用，请查看后忽略"
        elif skipped:
            detail = f"没有可以重试的失败（{skipped} 条重试也没用，请查看后忽略）"
        else:
            detail = "没有可以重试的失败"
        return {"ok": True, "retried": retried, "media_retried": media_retried, "skipped": skipped, "detail": detail}

    # ------------------------------------------------------------------
    # 指标
    # ------------------------------------------------------------------
    def _metrics_snapshot(self) -> dict[str, Any]:
        now = float(self._clock())
        day = day_key(now)
        start = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
        start_ts = start.timestamp()
        end_ts = (start + timedelta(days=1)).timestamp()
        today_raw = {name: self.activity.today(name, day=day) for name in _RAW_COUNTERS}
        total_raw = {name: self.activity.counter(name) for name in _RAW_COUNTERS}
        retrying = self.queue.retrying_count()
        # 已放弃、还没处理（未忽略）的发送失败：此刻数量；它们可能不是今天失败的，所以不计入今日「发送失败」
        abandoned = self.queue.failed_count(include_ignored=False)

        def build(src: dict[str, int], ignored: int) -> dict[str, int]:
            skipped = src["duplicates"] + src["skipped_no_rule"] + src["skipped_empty"]
            return {
                "received": src["received"],
                "matched": max(0, src["received"] - skipped),
                "forwarded": src["forwarded"],
                "partial": src["partial"],
                "failed": src["failed"],
                "media_failed": src["media_failed"],
                "ignored": ignored,
                "abandoned": abandoned,
                "recovered": src["recovered"],
                "skipped": skipped,
                "skipped_duplicate": src["duplicates"],
                "skipped_no_rule": src["skipped_no_rule"],
                "skipped_empty": src["skipped_empty"],
                "retrying": retrying,
            }

        today_ignored = self.queue.ignored_count(since=start_ts, until=end_ts)
        return {
            "day": day,
            "today": build(today_raw, today_ignored),
            "total": build(total_raw, self.queue.ignored_count()),
            "definitions": dict(_METRIC_DEFINITIONS),
        }

    def metrics(self) -> dict[str, Any]:
        return {"ok": True, **self._metrics_snapshot()}

    # ------------------------------------------------------------------
    # 设置
    # ------------------------------------------------------------------
    def settings(self) -> dict[str, Any]:
        return {"ok": True, "settings": dict(self._settings)}

    def save_settings(self, patch: Any) -> dict[str, Any]:
        if not isinstance(patch, dict):
            return {"ok": False, "detail": "设置没有保存，请检查下面的问题", "issues": ["设置格式不正确"]}
        # 只改了重试间隔时，也按当前「最多尝试次数」检查间隔个数是否对应
        check = dict(patch)
        if "retry_backoff_seconds" in check and "retry_max_attempts" not in check:
            check["retry_max_attempts"] = self._settings.get("retry_max_attempts", 4)
        issues = validate_settings(check)
        if issues:
            return {"ok": False, "detail": "设置没有保存，请检查下面的问题", "issues": issues}
        merged = dict(self._settings)
        merged.update(patch)
        merged = normalize_settings(merged)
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
        detail = "设置已保存并立即生效"
        pt = self._platform_types()
        if any(v.lower().startswith("qq_official") for v in pt.values()) and int(saved.get("max_media_per_batch", 9) or 9) > 1:
            detail += "（QQ 官方机器人每条消息仍最多 1 个媒体，不受这项影响）"
        return {"ok": True, "detail": detail}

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
        # 各类型条数（整张表、不受当前筛选影响），记录页筛选胶囊上的数字用；
        # 每条记录只有一个类型，所以各类型之和 = total = 全部（胶囊数字一定加得平）。
        raw_counts = self.activity.kind_counts()
        counts: dict[str, int] = {k: int(raw_counts.get(k, 0)) for k in ACTIVITY_KINDS}
        for k, n in raw_counts.items():
            if k not in counts:
                counts[k] = int(n)
        return {"ok": True, "events": events, "counts": counts, "total": sum(counts.values())}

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
    def send_test(self, raw_target: str, *, target_id: str = "") -> tuple[bool, str]:
        raw = str(raw_target or "").strip()
        tid = str(target_id or "").strip() or (raw if raw in self._targets else "")
        if tid:
            result = self.test_target(tid)
            return bool(result.get("ok")), str(result.get("detail") or "")
        if not raw:
            return False, "请告诉我要发到哪个 QQ 群或私聊，例如：/dyf test 123456"
        default_adapter = self._default_adapter() or "aiocqhttp"
        target = parse_target(raw, default_adapter)
        if target is None:
            return (
                False,
                "目标格式不对：请填 QQ 群号，或写成「平台:群:群号」（例如 aiocqhttp:GroupMessage:123456）",
            )
        try:
            self.sink.send(target, RenderedMessage(text=_TEST_MESSAGE_TEXT))
        except Exception as exc:  # noqa: BLE001 - 发送失败转为中文提示
            return False, f"发送失败：{error_text(exc)}"
        who = target_text(target, self.platform_name(target.adapter_id))
        return True, f"测试消息已发到 {who}，请到那边看看收到没有。"

    def test_alert(self) -> dict[str, Any]:
        """发一条测试告警到当前设置里的告警会话（走 AstrBot 现有消息通道，不受 5 分钟冷却限制）。"""
        target = ""
        fn = getattr(self.notifier, "target", None)
        if callable(fn):
            try:
                target = str(fn() or "").strip()
            except Exception:  # noqa: BLE001 - 读不到按未配置处理
                target = ""
        if not target:
            return {"ok": False, "detail": "还没有选告警通知会话：先在上面选一个会话，再点「发送测试告警」"}
        text = "「抖音消息搬运」测试告警\n收到这条消息，说明告警通知可以正常送达。"
        try:
            ok = bool(self.notifier.notify(text))
        except Exception:  # 发送失败只提示，不影响其它功能
            logger.warning("[douyin_mover] 发送测试告警失败", exc_info=True)
            ok = False
        if not ok:
            return {
                "ok": False,
                "detail": "测试告警没有发出去：请检查告警会话是否写对、AstrBot 里对应的 QQ 平台是否在线",
            }
        who = self._umo_label(target)
        return {"ok": True, "detail": f"测试告警已发到 {who}，请到那边看看收到没有"}

    def _umo_label(self, umo: str) -> str:
        """会话标识 → 给人看的名字：优先用目标资源的名字，其次「平台 · 群聊 编号」。"""
        parts = str(umo or "").split(":")
        if len(parts) != 3 or not parts[0] or not parts[2]:
            return str(umo or "")
        adapter, mtype, value = parts
        kind = "group" if mtype.lower().startswith("group") else "private"
        for res in self._targets.values():
            if res.adapter == adapter and res.kind == kind and res.value == value and res.display_name:
                return res.display_name
        platform = self.platform_name(adapter) or adapter
        kind_text = "群聊" if kind == "group" else "私聊"
        return f"{platform} · {kind_text} {value}"


# ----------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------
def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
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


def _sample_from(data: dict[str, Any]) -> IncomingMessage:
    """预览用的示例消息：界面上可以改几项示例内容（群聊 / 私聊、昵称、群名、标题、正文、链接）。"""
    base = sample_message()
    kind = str(data.get("source_kind") or data.get("kind") or "private")
    if kind == "group":
        group = str(data.get("group") or "示例群聊")
        nickname = str(data.get("nickname") or "小红")
        source = Source(kind="group", chat_id="sample_g", chat_name=group, sender_id="sample_u2", sender_name=nickname)
    else:
        nickname = str(data.get("nickname") or "阿明")
        source = Source(kind="private", chat_id="sample_u", chat_name=nickname)
    msg_kind = str(data.get("message_kind") or base.kind)
    return IncomingMessage(
        id=base.id,
        source=source,
        kind=msg_kind,
        text=str(data.get("desc") if data.get("desc") is not None else data.get("text", base.text)),
        title=str(data.get("title") if data.get("title") is not None else base.title),
        link=str(data.get("link") if data.get("link") is not None else base.link),
        media=list(base.media),
        ts=base.ts,
    )

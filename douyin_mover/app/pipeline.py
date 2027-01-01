"""消息流水线（应用层胶水）：来源事件 → 去重 → 规则命中 → 模板排版 → 入队；并记录活动、发告警。

同时实现来源监听器的三个回调（on_message / on_status / on_recovered），来源适配器只需要
把事件交给它；投递结果（on_delivery_result）直接绑到投递线程的 on_result 上。

- 去重：消息 id 在去重窗口内出现过就跳过（补拉消息也记去重键，避免之后实时重发）；
- 补拉回来的历史消息不转发（只记去重键；补拉报告单独记一条活动）；
- 没有任何内容可发的消息（例如空图片）直接跳过；
- 同一条消息 × 同一个目标只入队一次（重复命中、重复投递都被队列挡掉）；
- 每个「规则 + 目标」可以用自己的模板（规则里指定的 → 目标默认模板 → 内置默认模板）；
- 计数口径（见 app/activity.py）：收到 / 已转发 / 部分成功 / 失败按消息级统计，
  未命中规则 / 去重 / 空内容单独计为「跳过」；
- 发送由投递线程（delivery.worker）完成，这里不碰网络、不阻塞。

规则与设置支持传函数（每次现取），这样改完规则 / 设置不用重建流水线就能生效。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from ..core import format as fmt
from ..core import policy, router
from ..core.model import (
    ACCOUNT_STATE_TEXT,
    MESSAGE_KIND_TEXT,
    SKIP_REASON_TEXT,
    DeliveryJob,
    IncomingMessage,
    RecoveryReport,
    RenderedMessage,
    Route,
    SourceStatus,
    TargetRef,
)
from ..delivery.queue import DeliveryQueue
from .activity import ActivityLog, recovery_detail
from .alert_gate import AlertGate
from .dedupe import DedupeWindow
from .notify import dead_letter_text, needs_login_text, recovery_text, target_text

logger = logging.getLogger("douyin_mover.pipeline")

__all__ = ["Pipeline"]

DEFAULT_MAX_LENGTH = 1000
_PRUNE_EVERY = 100


class Pipeline:
    """一条消息 → 若干条投递任务；同时处理来源状态、补拉报告和投递结果。"""

    def __init__(
        self,
        queue: DeliveryQueue,
        routes: list[Route] | Callable[[], list[Route]],
        *,
        max_length: int | Callable[[], int] = DEFAULT_MAX_LENGTH,
        render: Callable[[IncomingMessage, TargetRef, str], RenderedMessage | None] | None = None,
        dedupe: DedupeWindow | None = None,
        activity: ActivityLog | None = None,
        notifier: Any = None,
        alert_gate: AlertGate | None = None,
        platform_name: Callable[[str], str] | None = None,
        target_label: Callable[[TargetRef], str] | None = None,
        on_enqueued: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self._queue = queue
        self._routes = routes
        self._max_length = max_length
        self._render = render
        self._dedupe = dedupe
        self._activity = activity
        self._notifier = notifier
        self._alert_gate = alert_gate
        self._platform_name = platform_name
        self._target_label = target_label
        self._on_enqueued = on_enqueued
        self._clock = clock
        self._since_prune = 0
        self._last_state = ""
        self._last_state_error = ""

    def _render_now(self, msg: IncomingMessage, target: TargetRef, template_id: str) -> RenderedMessage | None:
        """按「这个目标在这条规则里用的模板」排版；没有自定义渲染器时用内置默认格式。"""
        if self._render is None:
            return fmt.format_message(msg, max_length=self._max_length_now())
        return self._render(msg, target, template_id)

    def _count(self, name: str, amount: int, ts: float | None = None) -> None:
        if self._activity is None or not amount:
            return
        try:
            self._activity.add_counter(name, int(amount), ts=ts)
        except Exception:
            logger.warning("[douyin_mover] 写计数失败", exc_info=True)

    def _routes_now(self) -> list[Route]:
        value = self._routes() if callable(self._routes) else self._routes
        return list(value or [])

    def _max_length_now(self) -> int:
        value = self._max_length() if callable(self._max_length) else self._max_length
        try:
            return int(value)
        except (TypeError, ValueError):
            return DEFAULT_MAX_LENGTH

    # ------------------------------------------------------------------
    # 来源事件
    # ------------------------------------------------------------------
    def handle(self, msg: IncomingMessage) -> list[DeliveryJob]:
        """处理一条消息，返回本次新入队的任务（已过滤 / 无命中 / 重复时为空列表）。"""
        now = float(self._clock())
        if not policy.is_forwardable(msg):
            # 补拉回来的历史消息：只记去重键，不转发、不计入实时收到（补回数量由 on_recovered 记录）
            if self._dedupe is not None:
                self._dedupe.check_and_remember(policy.dedupe_key(msg), now)
            return []
        self._count("received", 1, now)
        if self._dedupe is not None and not self._dedupe.check_and_remember(policy.dedupe_key(msg), now):
            self._count("duplicates", 1, now)
            self._record_skip(msg, "duplicate")
            return []
        hits = router.resolve(msg, self._routes_now())
        if not hits:
            self._count("skipped_no_rule", 1, now)
            self._record_skip(msg, "no_rule")
            self._maybe_prune(now)
            return []
        jobs: list[DeliveryJob] = []
        rendered_count = 0
        for hit in hits:
            rendered = self._render_now(msg, hit.target, hit.route.template_for(hit.target))
            if rendered is None:
                continue
            rendered_count += 1
            job = self._queue.enqueue(msg.id, hit.route.id, hit.target, [rendered])
            if job is not None:
                jobs.append(job)
        if not rendered_count:
            self._count("skipped_empty", 1, now)
            self._record_skip(msg, "empty")
            self._maybe_prune(now)
            return []
        self._record_received(msg, hits, jobs)
        if jobs and self._on_enqueued is not None:
            try:
                self._on_enqueued()
            except Exception:
                logger.warning("[douyin_mover] 叫醒投递线程失败", exc_info=True)
        self._maybe_prune(now)
        return jobs

    def on_message(self, msg: IncomingMessage) -> None:
        """来源监听器回调入口（来源适配器的 on_message 直接绑到这里）。"""
        self.handle(msg)

    def on_delivery_result(self, job: DeliveryJob, ok: bool, error: str) -> None:
        """投递线程回调：发送成功记一条「已转发」，进死信记一条「发送失败」并告警一次。"""
        target = self._target_text(job.target)
        detail: dict[str, Any] = {
            "message_id": job.message_id,
            "route_id": job.route_id,
            "target": policy.target_key(job.target),
            "attempts": job.attempts,
        }
        if ok:
            self._record("forwarded", True, f"消息已发到 {target}", detail)
        else:
            detail["error"] = str(error or "")
            self._record("failed", False, f"发送失败（{target}）：{error}", detail)
            self._alert(
                f"dead:{detail['target']}",
                dead_letter_text(job, error, platform_name=self._platform_name_of(job.target)),
            )
        self._apply_outcome(job.message_id, policy.target_key(job.target), ok)

    def _apply_outcome(self, message_id: str, target_key: str, ok: bool) -> None:
        """消息级结果计数：所有目标成功 = 已转发；部分成功 = 部分成功；全部失败 = 发送失败。

        同一条消息重试成功后结果会变化（失败 → 已转发），计数做对应加减，保证数字能对上。
        """
        try:
            change = self._queue.record_outcome(message_id, target_key, ok, now=self._clock())
        except Exception:
            logger.warning("[douyin_mover] 记录消息结果失败", exc_info=True)
            return
        if change is None:
            return
        prev, new = change
        now = float(self._clock())
        if prev in ("forwarded", "partial", "failed"):
            self._count(prev, -1, now)
        self._count(new, 1, now)

    def on_target_recovered(self, target: TargetRef, failures: int) -> None:
        """某个目标从连续失败中恢复：记一条「状态变化」，清掉失败告警的冷却并发一条恢复提醒。"""
        key = policy.target_key(target)
        text = self._target_text(target)
        self._record(
            "state",
            True,
            f"发送到 {text} 已恢复正常（之前连续失败 {max(1, int(failures or 1))} 次）",
            {"target": key, "failures": int(failures or 0)},
        )
        if self._alert_gate is not None:
            try:
                self._alert_gate.clear(f"dead:{key}")
            except Exception:
                logger.warning("[douyin_mover] 清理告警冷却失败", exc_info=True)
        self._alert(
            f"dead:{key}",
            recovery_text(target, failures, platform_name=self._platform_name_of(target)),
            bypass=True,
        )

    def on_status(self, status: SourceStatus) -> None:
        """来源状态变化：记一条「状态变化」；变成「需要重新登录」时告警一次。"""
        prev = self._last_state
        if status.state == prev and status.last_error == self._last_state_error:
            return
        self._last_state = status.state
        self._last_state_error = status.last_error
        text = ACCOUNT_STATE_TEXT.get(status.state, status.state or "未知状态")
        who = f"「{status.nickname}」" if status.nickname else ""
        summary = f"抖音账号{who}：{text}"
        if status.state == "needs_login" and status.last_error:
            summary += f"（{status.last_error}）"
        self._record(
            "state",
            status.state != "needs_login",
            summary,
            {
                "state": status.state,
                "state_text": text,
                "nickname": status.nickname,
                "last_error": status.last_error,
            },
        )
        if status.state == "needs_login" and prev != "needs_login":
            self._alert("login", needs_login_text(status))
        elif status.state != "needs_login" and prev == "needs_login" and self._alert_gate is not None:
            try:
                self._alert_gate.clear("login")
            except Exception:
                logger.warning("[douyin_mover] 清理告警冷却失败", exc_info=True)

    def on_recovered(self, report: RecoveryReport) -> None:
        """断线补拉报告：只记录并分析原因（补回的消息不转发）。"""
        when = report.ts if report.ts else None
        recovered = max(0, int(report.recovered or 0))
        if report.ok and recovered:
            self._count("recovered", recovered, when)
        self._record(
            "recovered",
            report.ok,
            report.summary(),
            recovery_detail(report),
            ts=when,
        )

    def prune(self, now: float | None = None) -> int:
        """清理过期的去重键，返回删了几条。"""
        if self._dedupe is None:
            return 0
        return self._dedupe.prune(now)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _record(
        self,
        kind: str,
        ok: bool,
        summary: str,
        detail: dict[str, Any] | None = None,
        *,
        ts: float | None = None,
        count: int = 1,
    ) -> None:
        if self._activity is None:
            return
        try:
            self._activity.record(kind, ok, summary, detail, ts=ts, count=count)
        except Exception:
            logger.warning("[douyin_mover] 写活动记录失败", exc_info=True)

    def _alert(self, key: str, text: str, *, bypass: bool = False) -> None:
        """发一条告警；配了告警闸门就按冷却来（同一类问题短时间内只提醒一次）。"""
        gate = self._alert_gate
        if gate is not None:
            try:
                gate.send(key, text, bypass=bypass)
            except Exception:
                logger.warning("[douyin_mover] 发送告警失败", exc_info=True)
            return
        notifier = self._notifier
        if notifier is None:
            return
        try:
            notifier.notify(text)
        except Exception:
            logger.warning("[douyin_mover] 发送告警失败", exc_info=True)

    def _platform_name_of(self, target: TargetRef) -> str:
        if self._platform_name is None:
            return ""
        try:
            return str(self._platform_name(target.adapter_id) or "")
        except Exception:
            return ""

    def _target_text(self, target: TargetRef) -> str:
        """目标在活动记录里的叫法：优先用目标资源的名字（例如「通知群」），没有再退回「平台 · 群聊 编号」。"""
        if self._target_label is not None:
            try:
                label = str(self._target_label(target) or "").strip()
                if label:
                    return label
            except Exception:  # 取不到名字时退回默认叫法
                pass
        return target_text(target, self._platform_name_of(target))

    def _record_skip(self, msg: IncomingMessage, reason: str) -> None:
        source = _source_text(msg)
        kind = MESSAGE_KIND_TEXT.get(msg.kind, "消息")
        why = SKIP_REASON_TEXT.get(reason, "已跳过")
        detail = {
            "message_id": msg.id,
            "kind": msg.kind,
            "reason": reason,
            "reason_text": why,
            "source": {
                "kind": msg.source.kind,
                "chat_id": msg.source.chat_id,
                "chat_name": msg.source.chat_name,
                "sender_name": msg.source.sender_name,
            },
        }
        self._record("skipped", True, f"收到 {source} 的 {kind}，{why}，已跳过", detail)

    def _record_received(self, msg: IncomingMessage, hits: list[Any], jobs: list[DeliveryJob]) -> None:
        source = _source_text(msg)
        kind = MESSAGE_KIND_TEXT.get(msg.kind, "消息")
        if jobs:
            summary = f"收到 {source} 的 {kind}，已加入发送队列（{len(jobs)} 个目标）"
        elif hits:
            summary = f"收到 {source} 的 {kind}，目标已在队列中，未重复加入"
        else:
            summary = f"收到 {source} 的 {kind}，没有规则命中，未转发"
        detail = {
            "message_id": msg.id,
            "kind": msg.kind,
            "source": {
                "kind": msg.source.kind,
                "chat_id": msg.source.chat_id,
                "chat_name": msg.source.chat_name,
                "sender_name": msg.source.sender_name,
            },
            "routes": list(dict.fromkeys(h.route.id for h in hits)),
            "targets": [policy.target_key(h.target) for h in hits],
            "jobs": len(jobs),
        }
        self._record("received", True, summary, detail)

    def _maybe_prune(self, now: float) -> None:
        if self._dedupe is None:
            return
        self._since_prune += 1
        if self._since_prune < _PRUNE_EVERY:
            return
        self._since_prune = 0
        try:
            self._dedupe.prune(now)
        except Exception:
            logger.warning("[douyin_mover] 清理去重键失败", exc_info=True)


def _source_text(msg: IncomingMessage) -> str:
    src = msg.source
    if src.kind == "group":
        group = (src.chat_name or "").strip() or "未知群聊"
        sender = (src.sender_name or "").strip() or "未知用户"
        return f"{group} · {sender}"
    name = (src.chat_name or src.sender_name or "").strip()
    return name or "未知用户"

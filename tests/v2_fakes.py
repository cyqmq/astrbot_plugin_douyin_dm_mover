"""2.0 测试替身：假来源 / 假去向 / 假通知，实现各自端口协议。"""

from __future__ import annotations

from douyin_mover.core.model import (
    IncomingMessage,
    QrCodeInfo,
    RecoveryReport,
    RenderedMessage,
    SourceStatus,
    TargetRef,
)
from douyin_mover.delivery.ports import PlatformInfo, SendError


class FakeSource:
    """实现 DouyinSource + 可手动触发事件。"""

    def __init__(self, listener=None):
        self.listener = listener
        self.started = False
        self.stopped = False
        self.logged_out = False
        self.qr_requests = 0
        self.recover_calls = 0
        self.mfa_codes: list[str] = []
        self.emitted: list[IncomingMessage] = []
        self._status = SourceStatus()

    def bind(self, listener) -> None:
        self.listener = listener

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def status(self) -> SourceStatus:
        return self._status

    def request_qr(self) -> QrCodeInfo:
        self.qr_requests += 1
        return QrCodeInfo(url="https://example.invalid/qr", state="pending")

    def submit_mfa(self, code: str) -> bool:
        self.mfa_codes.append(code)
        return True

    def logout(self) -> None:
        self.logged_out = True

    def recover_now(self) -> RecoveryReport | None:
        self.recover_calls += 1
        return None

    # ---- 测试辅助 ----
    def emit(self, msg: IncomingMessage) -> None:
        self.emitted.append(msg)
        if self.listener is not None:
            self.listener.on_message(msg)

    def set_status(self, status: SourceStatus) -> None:
        self._status = status
        if self.listener is not None:
            self.listener.on_status(status)

    def emit_recovery(self, report: RecoveryReport) -> None:
        if self.listener is not None:
            self.listener.on_recovered(report)


class FakeSink:
    """实现 QqSink：记录发送内容，可模拟失败。"""

    def __init__(self, platforms: list[PlatformInfo] | None = None):
        self.sent: list[tuple[TargetRef, RenderedMessage]] = []
        self.starts: list[int] = []
        self.fail_times = 0
        self._platforms = platforms or [PlatformInfo(id="aiocqhttp", name="NapCat", type="aiocqhttp")]

    def send(self, target: TargetRef, message: RenderedMessage, *, start: int = 0) -> None:
        if self.fail_times > 0:
            self.fail_times -= 1
            raise SendError("模拟发送失败")
        self.starts.append(int(start))
        self.sent.append((target, message))

    def platforms(self) -> list[PlatformInfo]:
        return list(self._platforms)


class FakeNotifier:
    """实现 Notifier：记录告警文本。"""

    def __init__(self):
        self.notes: list[str] = []

    def notify(self, text: str) -> bool:
        self.notes.append(text)
        return True

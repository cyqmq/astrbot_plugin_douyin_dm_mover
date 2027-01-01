"""抖音来源端口：领域 / 应用层只依赖这里的接口，不依赖协议细节。"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..core.model import IncomingMessage, QrCodeInfo, RecoveryReport, SourceStatus


@runtime_checkable
class SourceListener(Protocol):
    """来源适配器向上报告事件。回调可能来自后台线程，实现方需自行保证线程安全。"""

    def on_message(self, msg: IncomingMessage) -> None: ...

    def on_status(self, status: SourceStatus) -> None: ...

    def on_recovered(self, report: RecoveryReport) -> None: ...


@runtime_checkable
class DouyinSource(Protocol):
    """抖音来源：登录控制 + 接收状态 + 手动补拉。"""

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def status(self) -> SourceStatus: ...

    def request_qr(self) -> QrCodeInfo: ...

    def submit_mfa(self, code: str) -> bool: ...

    def logout(self) -> None: ...

    def recover_now(self) -> RecoveryReport | None: ...

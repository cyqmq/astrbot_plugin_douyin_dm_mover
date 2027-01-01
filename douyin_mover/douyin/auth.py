"""扫码登录流程（@alemonjs/douyin 登录核心的 Python 移植封装）。

主路径：生成二维码 → 手机抖音扫码 → 需要时输入短信验证码（或账号密码）→ 拿到会话。
验证码/密码由 CodeWaiter 收集：界面调用 submit_mfa(code) 提交，等待方被唤醒。
任何失败都抛出带中文说明的 RuntimeError（不暴露协议/接口细节）。
"""
from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from ._log import logger
from .alemonjs import DouyinHttpPy, get_qrcode, poll_qr_confirm
from .alemonjs.device import setup_desktop_device

QR_STATES = ("pending", "scanned", "confirmed", "expired", "failed")


@dataclass
class LoginResult:
    """一次成功登录拿到的会话材料。"""

    cookie_str: str
    uid: str = ""
    sec_uid: str = ""
    device_id: str = ""
    profile: dict = field(default_factory=dict)
    bd_ticket: dict = field(default_factory=dict)


class CodeWaiter:
    """等待界面提交短信验证码或账号密码（线程安全，可取消）。

    - wait() 阻塞等待，返回用户提交的内容；超时/取消返回空串。
    - submit() 由界面调用；只有在等待中才接受，返回是否已接收。
    """

    def __init__(self, timeout: float = 300.0):
        self.timeout = max(30.0, float(timeout or 300.0))
        self._lock = threading.Lock()
        self._ev = threading.Event()
        self._code = ""
        self._waiting = False
        self._mobile = ""
        self._kind = ""  # sms | password
        self._cancelled = False

    @property
    def waiting(self) -> bool:
        with self._lock:
            return self._waiting

    @property
    def mobile(self) -> str:
        with self._lock:
            return self._mobile

    @property
    def kind(self) -> str:
        with self._lock:
            return self._kind

    def reset(self) -> None:
        with self._lock:
            self._ev.clear()
            self._code = ""
            self._waiting = False
            self._mobile = ""
            self._kind = ""
            self._cancelled = False

    def cancel(self) -> None:
        """取消当前等待（登出/停止登录时调用），不会再次接受提交。"""
        with self._lock:
            self._cancelled = True
            self._ev.set()

    def wait(self, mobile: str = "", kind: str = "sms", timeout: float | None = None) -> str:
        with self._lock:
            self._code = ""
            self._mobile = mobile or ""
            self._kind = kind or "sms"
            self._cancelled = False
            self._ev.clear()
            self._waiting = True
        try:
            got = self._ev.wait(self.timeout if timeout is None else timeout)
        finally:
            with self._lock:
                self._waiting = False
                self._mobile = ""
                self._kind = ""
        if not got:
            return ""
        with self._lock:
            if self._cancelled:
                return ""
            return self._code

    def submit(self, code: str) -> bool:
        value = str(code or "").strip()
        if not value:
            return False
        with self._lock:
            if not self._waiting or self._cancelled:
                return False
            self._code = value
            self._waiting = False  # 只接收一次提交；等待方被唤醒后收尾
            self._ev.set()
            return True


def qr_state_of(text: str) -> tuple[str, str]:
    """把轮询状态文字映射为 (二维码状态, 给用户看的说明)。"""
    raw = str(text or "").strip()
    low = raw.lower()
    if low == "scanned":
        return "scanned", "已扫码，请在手机上确认登录"
    if low == "confirmed":
        return "confirmed", "已确认登录"
    if low == "expired":
        return "expired", "二维码已过期，请重新获取"
    if low in ("canceled", "cancelled"):
        return "expired", "已取消登录"
    if low == "verifying":
        return "pending", "需要验证，请按提示操作"
    if low == "verified":
        return "pending", "验证通过，正在完成登录"
    if low == "new":
        return "pending", "等待扫码"
    return "pending", raw


def friendly_login_error(exc: BaseException | str) -> str:
    """把登录异常转成面向用户的中文说明（不出现接口/字段名）。"""
    text = str(exc or "").strip()
    low = text.lower()
    if "等待密码超时" in text:
        return "等待密码超时，请重新获取二维码"
    if "等待短信验证码超时" in text or "未收到短信验证码" in text:
        return "等待短信验证码超时，请重新获取二维码"
    if "expired" in low or "过期" in text:
        return "二维码已过期，请重新获取"
    if "安全验证" in text or "验证" in text and ("浏览器" in text or "1044" in text):
        return "登录需要额外安全验证，请在抖音 App 里按提示完成后再试一次"
    if "无可支持的验证方式" in text:
        return "当前账号需要额外验证，请稍后在抖音 App 里完成后再试"
    if "发送短信验证码失败" in text:
        return "发送短信验证码失败，请稍后重试"
    if "验证失败" in text or "验证码" in text and "失败" in text:
        return "验证没有通过，请检查后重试"
    if "timeout" in low or "超时" in text:
        return "等待扫码超时，请重新获取二维码"
    if not text:
        return "登录没有成功，请重试"
    return f"登录没有成功：{text[:80]}"


class LoginFlow:
    """一次扫码登录的完整流程（协程 login() 由来源适配器在后台线程里运行）。

    回调（都在登录线程里触发）：
    - on_qr(info: dict)            拿到二维码：{"qrcodeBase64", "qrcodeIndexUrl", "token", ...}
    - on_state(state: str, detail) 二维码状态变化：pending/scanned/confirmed/expired
    """

    def __init__(
        self,
        data_dir: str,
        *,
        waiter: CodeWaiter | None = None,
        on_qr: Callable[[dict], None] | None = None,
        on_state: Callable[[str, str], None] | None = None,
        timeout: float = 300.0,
        http_factory: Callable[[], object] | None = None,
    ):
        self._data_dir = data_dir
        self._waiter = waiter or CodeWaiter(timeout=timeout)
        self._on_qr = on_qr
        self._on_state = on_state
        self._timeout = max(60.0, float(timeout or 300.0))
        self._http_factory = http_factory

    def _emit_qr(self, info: dict) -> None:
        if self._on_qr is None:
            return
        try:
            self._on_qr(dict(info))
        except Exception as exc:
            logger.debug("on_qr 回调异常: %s", exc)

    def _emit_state(self, state: str, detail: str = "") -> None:
        if self._on_state is None:
            return
        try:
            self._on_state(state, detail)
        except Exception as exc:
            logger.debug("on_state 回调异常: %s", exc)

    async def login(self) -> LoginResult:
        http = self._http_factory() if self._http_factory is not None else DouyinHttpPy({})
        try:
            setup_desktop_device(os.path.join(self._data_dir, "device.json"), http)
        except Exception as exc:
            logger.debug("设备身份初始化失败（继续使用默认）: %s", exc)

        info = await asyncio.to_thread(get_qrcode, http)
        self._emit_qr(info)
        self._emit_state("pending", "等待扫码")

        async def on_status(text: str) -> None:
            state, detail = qr_state_of(text)
            self._emit_state(state, detail)

        async def on_mfa(req: dict) -> str:
            kind = str((req or {}).get("kind") or "sms")
            if kind == "password":
                password = await asyncio.to_thread(self._waiter.wait, "", "password")
                if not password:
                    raise RuntimeError("等待密码超时")
                self._emit_state("pending", "密码已提交，正在验证")
                return password
            mobile = str((req or {}).get("maskedMobile") or "")
            code = await asyncio.to_thread(self._waiter.wait, mobile, "sms")
            if not code:
                raise RuntimeError("等待短信验证码超时")
            self._emit_state("pending", "验证码已提交，正在验证")
            return code

        session = await poll_qr_confirm(
            http,
            info["token"],
            {
                "timeoutMs": int(self._timeout * 1000),
                "onStatus": on_status,
                "onMfa": on_mfa,
            },
        )
        profile = session.get("profile") if isinstance(session.get("profile"), dict) else {}
        ticket = session.get("bd_ticket") if isinstance(session.get("bd_ticket"), dict) else {}
        device_id = str(getattr(http, "device_id", "") or "") if http.has_desktop_device() else ""
        return LoginResult(
            cookie_str=str(session.get("cookies") or ""),
            uid=str(session.get("platformUid") or ""),
            sec_uid=str(profile.get("sec_uid") or ""),
            device_id=device_id,
            profile=dict(profile),
            bd_ticket=dict(ticket),
        )


__all__ = [
    "QR_STATES",
    "CodeWaiter",
    "LoginFlow",
    "LoginResult",
    "friendly_login_error",
    "qr_state_of",
]

"""登录态失效检测：关闭码/关键字 + 静默看门狗。"""
from __future__ import annotations

import time

DEFAULT_CLOSE_CODES = (4010, 4011, 4012)
DEFAULT_KEYWORDS = ("session", "token", "unauthorized", "auth", "login")


class AuthFailureDetector:
    def __init__(
        self,
        close_codes: list[int] | None = None,
        keywords: list[str] | None = None,
        watchdog_minutes: int = 30,
    ):
        self.close_codes = set(close_codes if close_codes is not None else DEFAULT_CLOSE_CODES)
        self.keywords = [
            k.lower() for k in (keywords if keywords is not None else DEFAULT_KEYWORDS) if k
        ]
        self.watchdog_seconds = max(0, int(watchdog_minutes or 0)) * 60

    def check_close(self, close_code: int | None, close_msg: str = "") -> bool:
        if close_code is not None:
            try:
                if int(close_code) in self.close_codes:
                    return True
            except (TypeError, ValueError):
                pass
        # 兼容旧格式：详情文字里带 "status_code=4011, msg=..."，没有单独传关闭码时也识别
        text = str(close_msg or "")
        if self.close_codes and "status_code=" in text:
            for piece in text.split("status_code=", 1)[1].split(",", 1)[0].strip().split():
                try:
                    if int(piece) in self.close_codes:
                        return True
                except ValueError:
                    pass
        return self.check_text(text)

    def check_error(self, error) -> bool:
        return self.check_text(str(error))

    def check_text(self, text: str) -> bool:
        if not text:
            return False
        low = str(text).lower()
        return any(k in low for k in self.keywords)

    def check_silence(self, last_frame_ts: float | None, now: float | None = None) -> bool:
        """看门狗：长时间无帧视为僵死。None 表示从未有帧。"""
        if self.watchdog_seconds <= 0:
            return False
        if last_frame_ts is None:
            return True
        current = time.time() if now is None else now
        return (current - last_frame_ts) > self.watchdog_seconds


__all__ = ["DEFAULT_CLOSE_CODES", "DEFAULT_KEYWORDS", "AuthFailureDetector"]

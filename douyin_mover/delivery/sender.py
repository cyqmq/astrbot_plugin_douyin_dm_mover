"""QQ 发送端（AstrBot 适配器）：把排版好的内容发到 AstrBot 的 QQ 平台实例。

实际发送路径与旧版验证过的一致：`context.send_message(会话标识, MessageChain)`。
会话标识（UMO）= `{平台实例id}:{GroupMessage|FriendMessage}:{群号或QQ号}`。

投递线程在后台线程里跑，而 `context.send_message` 是协程：插件装配时传入 `submit`
（把协程交给 AstrBot 的事件循环执行并等结果）；单测没传时用 `asyncio.run` 直接跑完。

媒体规则：
- 图片 / 表情 → `Image.fromURL`；
- 视频 → `Video.fromURL`；
- 语音 → 文字「语音：地址」（QQ 不保证能直接发外链语音）；
- 媒体超过每批上限时拆成多条 QQ 消息，文字只在第一条里。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from ..core.model import RenderedMessage, TargetRef
from .ports import PlatformInfo, SendError

logger = logging.getLogger("douyin_mover.delivery")

__all__ = ["AstrBotQqSink", "platform_infos", "umo_of"]

_MESSAGE_TYPES = {"group": "GroupMessage", "private": "FriendMessage"}
_IMAGE_TYPES = ("image", "emoji")


def umo_of(target: TargetRef) -> str:
    """目标 → AstrBot 会话标识；目标类型不认识时直接报不可重试的错。"""
    mtype = _MESSAGE_TYPES.get(target.kind)
    if mtype is None:
        raise SendError(f"不支持的目标类型：{target.kind}", retryable=False)
    return f"{target.adapter_id}:{mtype}:{target.target_id}"


def _platform_info_of(instance: Any) -> PlatformInfo | None:
    meta = getattr(instance, "metadata", None) or getattr(instance, "meta", None) or {}
    if isinstance(meta, dict):
        pid = str(meta.get("id") or "")
        ptype = str(meta.get("type") or "")
        name = str(meta.get("name") or "")
    else:
        pid = str(getattr(meta, "id", "") or "")
        ptype = str(getattr(meta, "type", "") or "")
        name = str(getattr(meta, "name", "") or "")
    if not pid:
        # 没有 metadata 的适配器：回退实例 config 里的 id（manager.load_platform 用它做实例标识）
        cfg = getattr(instance, "config", None) or {}
        if isinstance(cfg, dict):
            pid = pid or str(cfg.get("id") or "")
            ptype = ptype or str(cfg.get("type") or "")
            name = name or str(cfg.get("name") or "")
    if not pid:
        return None
    return PlatformInfo(id=pid, name=name or ptype or pid, type=ptype)


def platform_infos(context: Any) -> list[PlatformInfo]:
    """从 AstrBot 的 platform_manager 读已加载的平台实例；读不到返回空列表。"""
    manager = getattr(context, "platform_manager", None)
    if manager is None:
        return []
    try:
        instances = manager.get_insts()
    except Exception:
        logger.warning("[douyin_mover] 读取平台实例列表失败", exc_info=True)
        return []
    out: list[PlatformInfo] = []
    for instance in instances or []:
        info = _platform_info_of(instance)
        if info is not None:
            out.append(info)
    return out


class AstrBotQqSink:
    """实现 QqSink：把 RenderedMessage 转成 MessageChain 发到指定 QQ 目标。"""

    def __init__(
        self,
        context: Any,
        *,
        submit: Callable[[Awaitable[Any]], Any] | None = None,
        max_media_per_batch: int = 9,
    ):
        self._context = context
        self._submit = submit
        self._max_media_per_batch = max(1, int(max_media_per_batch or 1))

    def platforms(self) -> list[PlatformInfo]:
        return platform_infos(self._context)

    def send(self, target: TargetRef, message: RenderedMessage) -> None:
        umo = umo_of(target)
        for chain in self.build_chains(message):
            coro = self._context.send_message(umo, chain)
            try:
                self._run(coro)
            except Exception as exc:
                _close_coro(coro)
                text = str(exc).strip() or type(exc).__name__
                raise SendError(text) from exc

    def build_chains(self, message: RenderedMessage) -> list[Any]:
        """一条排版结果 → 若干条 QQ 消息（没有内容可发时抛不可重试的 SendError）。"""
        from astrbot.api.event import MessageChain
        from astrbot.api.message_components import Image, Plain, Video

        text = message.text or ""
        media = [m for m in message.media if m.url]
        batch = self._max_media_per_batch
        batches = [media[i : i + batch] for i in range(0, len(media), batch)] or [[]]
        chains: list[Any] = []
        for idx, items in enumerate(batches):
            parts: list[Any] = []
            if idx == 0 and text:
                parts.append(Plain(text))
            for m in items:
                if m.type in _IMAGE_TYPES:
                    parts.append(Image.fromURL(m.url))
                elif m.type == "video":
                    parts.append(Video.fromURL(m.url))
                elif m.type == "voice":
                    parts.append(Plain(f"语音：{m.url}"))
            if parts:
                chains.append(MessageChain(parts))
        if not chains:
            raise SendError("没有可发送的内容", retryable=False)
        return chains

    def _run(self, coro: Awaitable[Any]) -> Any:
        if self._submit is not None:
            return self._submit(coro)
        return asyncio.run(coro)


def _close_coro(coro: Any) -> None:
    """提交失败时把没跑完的协程关掉，避免「coroutine was never awaited」警告。"""
    close = getattr(coro, "close", None)
    if callable(close):
        try:
            close()
        except RuntimeError:
            pass

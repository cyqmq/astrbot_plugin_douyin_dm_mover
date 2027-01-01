"""QQ 发送端（AstrBot 适配器）：把排版好的内容发到 AstrBot 的 QQ 平台实例。

实际发送路径与旧版验证过的一致：`context.send_message(会话标识, MessageChain)`。
会话标识（UMO）= `{平台实例id}:{GroupMessage|FriendMessage}:{群号或QQ号}`。
`context.send_message` 找不到对应平台时**不抛异常**，而是返回 False（老版本返回 None），
所以这里必须检查返回值：False 当作发送失败，不能当成已送达。

投递线程在后台线程里跑，而 `context.send_message` 是协程：插件装配时传入 `submit`
（把协程交给 AstrBot 的事件循环执行并等结果）；单测没传时用 `asyncio.run` 直接跑完。

媒体规则（按平台区分，参考 AstrBot QQ 官方适配器 PR #8376 / #6063）：
- 图片 / 表情 → `Image.fromURL`；视频 → `Video.fromURL`；语音 → 文字「语音：地址」；
- QQ 官方机器人（平台类型 `qq_official*`，含 webhook 与第三方完整版）一条消息只能带
  一个媒体，所以按「一条消息一个媒体」拆开，文字跟第一个媒体一起发（与官方适配器
  自己的拆分规则一致，老版本 AstrBot 也能发）；
- 其它平台（如 NapCat / aiocqhttp）按「每批最多媒体数」拆成多条 QQ 消息，文字只在第一条；
- 文字超过单条安全字数（QQ 单条约 4500 字）时按行边界拆成多条，不丢内容。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from ..core.model import RenderedMessage, TargetRef
from .ports import PlatformInfo, SendError

logger = logging.getLogger("douyin_mover.delivery")

__all__ = ["TEXT_PER_MESSAGE", "AstrBotQqSink", "platform_infos", "run_awaitable", "split_text", "umo_of"]

_MESSAGE_TYPES = {"group": "GroupMessage", "private": "FriendMessage"}
_IMAGE_TYPES = ("image", "emoji")
# 单条 QQ 消息的字数安全线：超过这个字数的文字一定按换行拆成多条发出
TEXT_PER_MESSAGE = 3500
_TEXT_PER_MESSAGE = TEXT_PER_MESSAGE
_OFFICIAL_MEDIA_PER_MESSAGE = 1


def umo_of(target: TargetRef) -> str:
    """目标 → AstrBot 会话标识；目标类型不认识时直接报不可重试的错。"""
    mtype = _MESSAGE_TYPES.get(target.kind)
    if mtype is None:
        raise SendError(f"不支持的目标类型：{target.kind}", retryable=False)
    return f"{target.adapter_id}:{mtype}:{target.target_id}"


def split_text(text: str, limit: int) -> list[str]:
    """把长文字按行边界切成若干段（单行超长时硬切），每段不超过 limit 字。"""
    if not text:
        return []
    if limit <= 0 or len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if not current:
            current = line
        elif len(current) + 1 + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current = current + "\n" + line
    if current or not chunks:
        chunks.append(current)
    return chunks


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
        max_media_per_batch: int | Callable[[], int] = 9,
        max_text_per_message: int | Callable[[], int] = _TEXT_PER_MESSAGE,
    ):
        self._context = context
        self._submit = submit
        # 支持传函数（每次现取）：改设置里的「每批最多媒体数 / 每条消息最多字数」后立即生效，不用重建发送端
        self._max_media_per_batch = max_media_per_batch
        self._max_text_per_message = max_text_per_message

    def _max_text_now(self) -> int:
        value = self._max_text_per_message() if callable(self._max_text_per_message) else self._max_text_per_message
        try:
            return max(1, min(TEXT_PER_MESSAGE, int(value or TEXT_PER_MESSAGE)))
        except (TypeError, ValueError):
            return TEXT_PER_MESSAGE

    def _max_media_now(self) -> int:
        value = self._max_media_per_batch() if callable(self._max_media_per_batch) else self._max_media_per_batch
        try:
            return max(1, int(value or 1))
        except (TypeError, ValueError):
            return 9

    def platforms(self) -> list[PlatformInfo]:
        return platform_infos(self._context)

    def media_per_message(self, target: TargetRef) -> int:
        """该目标一条 QQ 消息最多带几个媒体（QQ 官方机器人只能带 1 个）。"""
        ptype = ""
        for info in self.platforms():
            if info.id == target.adapter_id and info.type:
                ptype = info.type.lower()
                break
        if not ptype:
            # 读不到平台列表（例如单测没装 platform_manager）：按适配器 id 猜
            ptype = str(target.adapter_id or "").lower()
        if ptype.startswith("qq_official"):
            return _OFFICIAL_MEDIA_PER_MESSAGE
        return self._max_media_now()

    def send(self, target: TargetRef, message: RenderedMessage, *, start: int = 0) -> int:
        """把一条排版结果发出去，返回一共拆成了几条 QQ 消息。

        start：从第几条开始发（上一次已经发出去几条）。一条消息被拆成多条 QQ 消息时，
        中途失败只记下已发成功几条，重试时从下一条接着发，不重发已经发出去的。
        """
        umo = umo_of(target)
        per_message = self.media_per_message(target)
        chains = self.build_chains(message, media_per_message=per_message)
        begin = max(0, int(start or 0))
        for index in range(begin, len(chains)):
            chain = chains[index]
            coro = self._context.send_message(umo, chain)
            try:
                result = run_awaitable(coro, self._submit)
            except Exception as exc:
                text = str(exc).strip() or type(exc).__name__
                raise SendError(text, progress=index if index > begin else None) from exc
            if result is False:
                raise SendError(
                    f"找不到 QQ 平台「{target.adapter_id}」，请检查 AstrBot 里的平台配置",
                    retryable=False,
                    progress=index if index > begin else None,
                )
        return len(chains)

    def build_chains(self, message: RenderedMessage, *, media_per_message: int | None = None) -> list[Any]:
        """一条排版结果 → 若干条 QQ 消息（没有内容可发时抛不可重试的 SendError）。"""
        from astrbot.api.event import MessageChain
        from astrbot.api.message_components import Image, Plain, Video

        text = message.text or ""
        text_chunks = split_text(text, self._max_text_now()) if text.strip() else []
        media = [m for m in message.media if m.url]
        per = max(1, int(media_per_message or self._max_media_now()))
        batches = [media[i : i + per] for i in range(0, len(media), per)]

        chains: list[Any] = []

        def add(parts: list[Any]) -> None:
            if parts:
                chains.append(MessageChain(parts))

        def media_parts(items: list[Any]) -> list[Any]:
            parts: list[Any] = []
            for m in items:
                if m.type in _IMAGE_TYPES:
                    parts.append(Image.fromURL(m.url))
                elif m.type == "video":
                    parts.append(Video.fromURL(m.url))
                elif m.type == "voice":
                    parts.append(Plain(f"语音：{m.url}"))
            return parts

        if text_chunks:
            first: list[Any] = [Plain(text_chunks[0])]
            if batches:
                first.extend(media_parts(batches.pop(0)))
            add(first)
            for chunk in text_chunks[1:]:
                add([Plain(chunk)])
        for items in batches:
            add(media_parts(items))
        if not chains:
            raise SendError("没有可发送的内容", retryable=False)
        return chains


def run_awaitable(coro: Awaitable[Any], submit: Callable[[Awaitable[Any]], Any] | None = None) -> Any:
    """把协程跑完并返回结果：优先交给 AstrBot 事件循环（submit），否则 asyncio.run。

    失败时把没跑完的协程关掉再抛出，避免「coroutine was never awaited」警告。
    """
    try:
        if submit is not None:
            return submit(coro)
        return asyncio.run(coro)
    except BaseException:
        _close_coro(coro)
        raise


def _close_coro(coro: Any) -> None:
    """提交失败时把没跑完的协程关掉，避免「coroutine was never awaited」警告。"""
    close = getattr(coro, "close", None)
    if callable(close):
        try:
            close()
        except RuntimeError:
            pass

"""RetryManager：周期重试失败发送的消息（按失败缓存中的投递配方保真重建）。"""
from __future__ import annotations

import asyncio

from astrbot.api import logger

from dyf_core import card as card_renderer
from dyf_core.cache_manager import CacheManager
from dyf_core.card import render_card_safe as _default_render_card_safe
from dyf_core.message_builder import MessageBuilder
from dyf_core.message_sender import MessageSender
from dyf_core.model import InboundMessage

# 模块级别名：测试可 patch dyf_core.card.render_card_safe 或本模块 render_card_safe
render_card_safe = _default_render_card_safe


class RetryManager:
    def __init__(
        self,
        cache: CacheManager,
        sender: MessageSender,
        builder: MessageBuilder,
        interval_seconds: int = 1800,
        enabled: bool = True,
        max_attempts: int = 5,
    ):
        self.cache = cache
        self.sender = sender
        self.builder = builder
        self.interval_seconds = max(60, int(interval_seconds or 1800))
        self.enabled = enabled
        self.max_attempts = max(1, int(max_attempts or 5))

    async def run(self) -> None:
        if not self.enabled:
            return
        while True:
            await asyncio.sleep(self.interval_seconds)
            try:
                await self.retry_failed()
            except Exception as e:
                logger.error(f"[dyf] 周期重试失败: {e}")

    @staticmethod
    def _as_chain_list(built) -> list:
        """把 build_chain / build_template_chains 的返回值统一成链列表（过滤 None）。"""
        if built is None:
            return []
        if isinstance(built, list):
            return [c for c in built if c is not None]
        return [built]

    def _build_chains(self, msg: InboundMessage, payload) -> list:
        """按失败条目 payload 配方重建消息链；payload 缺失/无效时回退 build_chain(msg)。"""
        if isinstance(payload, dict):
            items = payload.get("items")
            if isinstance(items, list) and items:
                result: list = []
                for item in items:
                    if not isinstance(item, dict):
                        logger.debug(f"[dyf] 投递配方项非对象，跳过: {item!r}")
                        continue
                    kind = item.get("kind")
                    if kind == "template":
                        built = self.builder.build_template_chains(
                            item.get("tpl") or {}, msg
                        )
                    elif kind == "default":
                        card_image = None
                        if item.get("card_image"):
                            fn = render_card_safe
                            if fn is _default_render_card_safe:
                                fn = card_renderer.render_card_safe
                            card_image = fn(msg)
                        media = item.get("media")
                        with_text = bool(item.get("with_text", True))
                        built = self.builder.build_chain(
                            msg,
                            card_image=card_image,
                            media=media,
                            with_text=with_text,
                        )
                    else:
                        logger.debug(f"[dyf] 未知投递配方项类型，跳过: {kind!r}")
                        continue
                    chains_item = self._as_chain_list(built)
                    try:
                        skip = int(item.get("skip") or 0)
                    except (TypeError, ValueError):
                        skip = 0
                    if skip > 0:
                        chains_item = chains_item[skip:]
                    result.extend(chains_item)
                if result:
                    return result
        # 旧条目（无 payload）或配方未产出任何有效链 → 回退整体重建
        return self._as_chain_list(self.builder.build_chain(msg))

    async def retry_failed(self) -> None:
        for entry in self.cache.get_failed():
            try:
                if not isinstance(entry, dict):
                    logger.warning(f"[dyf] 失败条目格式异常，跳过: {entry!r}")
                    continue
                target = entry.get("target", "")
                data = entry.get("msg")
                if not target or not isinstance(data, dict):
                    logger.warning(f"[dyf] 失败条目缺少 target/msg，跳过: {entry!r}")
                    continue
                try:
                    msg = InboundMessage.from_dict(data)
                except (TypeError, ValueError, KeyError) as e:
                    logger.warning(
                        f"[dyf] 失败条目消息解析失败，保留跳过: {target}: {e}"
                    )
                    continue
                msg_id = msg.message_id
                chains = self._build_chains(msg, entry.get("payload"))
                if not chains:
                    logger.warning(
                        f"[dyf] 重试构建消息链为空，按失败计: {target} {msg_id}"
                    )
                    n = self.cache.increment_attempts(target, msg_id)
                    if n >= self.max_attempts:
                        self.cache.remove_failed(target, msg_id)
                        logger.warning(f"[dyf] 重试超限({n})丢弃: {target} {msg_id}")
                    continue
                ok_all = True
                for chain in chains:
                    ok, _ = await self.sender.send(target, chain)
                    if not ok:
                        ok_all = False
                        break
                if ok_all:
                    self.cache.remove_failed(target, msg_id)
                    logger.info(f"[dyf] 重试发送成功: {target}")
                else:
                    n = self.cache.increment_attempts(target, msg_id)
                    if n >= self.max_attempts:
                        self.cache.remove_failed(target, msg_id)
                        logger.warning(f"[dyf] 重试超限({n})丢弃: {target} {msg_id}")
                    else:
                        logger.info(
                            f"[dyf] 重试发送失败，已尝试 {n}/{self.max_attempts} 次: "
                            f"{target} {msg_id}"
                        )
            except Exception as e:
                logger.error(f"[dyf] 重试条目处理异常，跳过: {e}")

"""ForwardManager：转发编排。流程见 DESIGN.md §6.3。"""
from __future__ import annotations

import copy
import hashlib
import time
from dataclasses import dataclass, field

from astrbot.api import logger
from astrbot.api.event import MessageChain

from dyf_config import DEFAULT_DATA_DIR
from dyf_core.alert import AlertService
from dyf_core.cache_manager import CacheManager
from dyf_core.card import render_card_safe
from dyf_core.message_builder import MessageBuilder
from dyf_core.message_sender import MessageSender, is_qq_official_group_target
from dyf_core.model import InboundMessage, MessageType
from dyf_core.ratelimit import RateLimiter
from dyf_core.retry_manager import RetryManager
from dyf_core.router import Route, RouteResolver, _migrate_tgt_cards
from dyf_core.rules import (
    ComposeRule,
    KeywordFilterRule,
    SenderBlacklistRule,
    SenderWhitelistRule,
)
from dyf_core.tracker import RecentStore


def _csv(value) -> list[str]:
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    if isinstance(value, str):
        return [x.strip() for x in value.split(",") if x.strip()]
    return []


@dataclass
class DeliveryReport:
    """一次 handle 的结构化投递结果（调用方可忽略返回值）。"""

    ok_count: int = 0
    fail_count: int = 0
    fail_errors: list[str] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    dropped_reason: str | None = None


@dataclass
class _TargetResult:
    """单目标投递统计（内部使用）。"""

    target: str
    ok: int = 0
    fail: int = 0
    errors: list[str] = field(default_factory=list)
    skipped: bool = False


class ForwardManager:
    def __init__(self, context, config: dict):
        self.context = context
        self.config = config
        self.data_dir = config.get("_data_dir") or DEFAULT_DATA_DIR
        self._migrate_templates(config)

        self.dedup_enabled = bool(config.get("dedup_enabled", True))
        self.cache = CacheManager(
            self.data_dir,
            window_seconds=config.get("dedup_window_seconds", 300),
        )
        self.rate = RateLimiter(
            global_enabled=config.get("rate_limit_global_enabled", True),
            global_max_per_min=config.get("rate_limit_global_max_per_min", 30),
            sender_enabled=config.get("rate_limit_sender_enabled", True),
            sender_max_per_min=config.get("rate_limit_sender_max_per_min", 10),
        )
        _migrate_tgt_cards(config)   # 路由级 template_card → 连接级 tgt_cards + 实体（幂等，写回 config）
        self.router = RouteResolver(config.get("routes"), config.get("template_cards"))
        # qq_official 仅群聊（私聊主动消息受限）：配置加载时剔除非群聊 UMO
        for k in ("default_target_group", "alert_target"):
            v = str(config.get(k, "") or "")
            if v and not is_qq_official_group_target(v):
                logger.warning(
                    f"[dyf] {k} 含 qq_official 非群聊 UMO，已忽略（官方机器人私聊受限）"
                )
                config[k] = ""
        self.default_target_group = str(config.get("default_target_group", "") or "")
        self.builder = MessageBuilder(
            header_template=config.get("header_template", ""),
            include_link=config.get("include_link", True),
            max_length=config.get("max_message_length", 1000),
            templates=config.get("templates") or [],
            markdown_enabled=bool(config.get("markdown_enabled", True)),
            sanitize_body=bool(config.get("sanitize_body", True)),
            # 传 config 引用：模板保存（templates_set）后动态读即时生效，无需重载插件
            config=config,
        )
        self.sender = MessageSender(
            context,
            qq_adapter_id=config.get("qq_adapter_id", "aiocqhttp"),
            markdown_enabled=bool(config.get("markdown_enabled", True)),
        )
        self.retry = RetryManager(
            self.cache,
            self.sender,
            self.builder,
            interval_seconds=config.get("retry_interval_seconds", 1800),
            enabled=bool(config.get("retry_enabled", True)),
            max_attempts=config.get("retry_max_attempts", 5),
        )
        self.card_enabled = bool(config.get("card_enabled", True))
        self.max_media_per_batch = int(config.get("max_media_per_batch", 9) or 0)
        self.alert = AlertService(
            context,
            alert_target=config.get("alert_target", ""),
            alert_only_once=config.get("alert_only_once", True),
        )
        self.require_peer = bool(config.get("require_peer", False))
        self.global_filter = ComposeRule(
            [
                KeywordFilterRule(_csv(config.get("keyword_filters"))),
            ]
        )
        # 发送者名单：候选 uid = sender_id / peer_id（黑名单优先于白名单）
        self.sender_blacklist = SenderBlacklistRule(config.get("senders_blacklist"))
        self.sender_whitelist = SenderWhitelistRule(config.get("senders_whitelist"))
        self._in_flight: set[str] = set()
        self.tracker = RecentStore()

    @staticmethod
    def _migrate_templates(config: dict) -> None:
        version = int(config.get("template_version") or 0)
        if version >= 2:
            return
        templates = config.get("templates") or []
        migrated = []
        for t in templates:
            if not isinstance(t, dict):
                continue
            if t.get("blocks"):
                migrated.append(t)
                continue
            content = str(t.get("content") or "")
            migrated.append(
                {
                    "id": t.get("id") or "default",
                    "name": t.get("name") or "默认模板",
                    "blocks": [{"type": "text", "data": {"text": content}}] if content else [],
                    "for_media": bool(t.get("for_media", False)),
                    "auto": True,
                }
            )
        if not migrated and config.get("header_template"):
            migrated.append(
                {
                    "id": "default",
                    "name": "默认模板",
                    "blocks": [
                        {"type": "text", "data": {"text": str(config.get("header_template"))}}
                    ],
                    "for_media": False,
                    "auto": True,
                }
            )
        config["templates"] = migrated
        config["template_version"] = 2
        logger.info("[dyf] 模板结构已迁移至 v2（content → text 积木）")

    # ---- 准入判定（来源/类型/对端/关键词/发送者名单）----
    def _source_enabled(self, platform: str) -> bool:
        sources = self.config.get("sources") or {}
        if isinstance(sources, dict) and platform in sources:
            return bool(sources[platform].get("enabled", True))
        return True

    def _type_enabled(self, msg: InboundMessage) -> bool:
        sources = self.config.get("sources") or {}
        if isinstance(sources, dict) and msg.source_platform in sources:
            types = sources[msg.source_platform].get("types") or {}
            if isinstance(types, dict):
                return bool(types.get(msg.type.value, True))
        # 无 sources 配置时回退到顶层 types_* 开关
        key = "types_" + msg.type.value
        return bool(self.config.get(key, True))

    def _admission_drop(self, msg: InboundMessage) -> str | None:
        """准入判定集中入口：返回丢弃原因，None 表示放行。"""
        if msg.is_outgoing:
            return "outgoing"
        if not self._source_enabled(msg.source_platform):
            return "source_disabled"
        if not self._type_enabled(msg):
            return "type_disabled"
        if self.require_peer and msg.peer_id is None:
            return "peer_unknown"
        if not self.global_filter.evaluate(msg):
            return "keyword_filter"
        if not self.sender_blacklist.evaluate(msg):
            return "sender_blacklist"
        if not self.sender_whitelist.evaluate(msg):
            return "sender_whitelist"
        return None

    @staticmethod
    def _log_drop(msg: InboundMessage, reason: str) -> None:
        """丢弃日志：保留原语义并带原因。"""
        if reason == "peer_unknown":
            logger.debug("[dyf] 未解析对端且 require_peer=true，跳过(peer_unknown)")
        elif reason == "keyword_filter":
            logger.debug("[dyf] 全局过滤命中，跳过(keyword_filter)")
        else:
            logger.debug(
                f"[dyf] 丢弃({reason}): message_id={msg.message_id} type={msg.type.value} "
                f"peer={msg.peer_id} sender={msg.sender_id}"
            )

    def _dedup_key(self, msg: InboundMessage) -> str:
        # 视频卡：抖音 WS 同一作品推两帧（server_message_id 不同、conv 一标准一纯数字），
        # 用作品 itemId 去重（同视频窗口内只转一次）
        if msg.type == MessageType.VIDEO_CARD and msg.card:
            item = str(msg.card.get("itemId") or msg.card.get("item_id") or "")
            if item:
                return f"video:{item}"
        # 图片合集：图集按分享 id 去重（抖音推两帧、media_urls 可能未填充）；
        # 否则两帧 media_urls 相同用内容指纹
        if msg.type == MessageType.IMAGE:
            si = str((msg.card or {}).get("share_item_id") or "")
            if si:
                return f"album:{si}"
            if msg.media_urls:
                return "img:" + hashlib.md5(
                    "|".join(sorted(str(u) for u in msg.media_urls)).encode()
                ).hexdigest()
        if msg.message_id:
            return msg.message_id
        # 会话聚合：群聊按群聚合、单聊按对端聚合（群内多成员不被当多来源）
        conv = msg.group_id or msg.peer_id or ""
        return hashlib.md5(
            f"{msg.source_platform}:{conv}:{msg.type}:{msg.text}".encode()
        ).hexdigest()

    def _resolve_targets(self, msg: InboundMessage) -> list[tuple[Route | None, str]]:
        hits = self.router.resolve(msg)
        if hits:
            return hits
        if self.default_target_group:
            # 兼容 UMO（含冒号，如 aiocqhttp:GroupMessage:123456）/纯群号/qq:group
            origin, _ = self.sender.normalize_target(self.default_target_group)
            if origin:
                return [(None, origin)]   # 默认组：无路由（无模板卡替换）
        return []

    def _route_tcard(self, route: Route | None, target: str) -> dict | None:
        """连接级模板卡：route.tgt_cards[target] → router.template_cards 实体（enabled && templates 非空）。
        无映射/未启用/空模板 → None（该目标直连，走 build_chain）。"""
        if not route:
            return None
        tcard_id = (route.tgt_cards or {}).get(target)
        if not tcard_id:
            return None
        tc = self.router.template_cards.get(str(tcard_id))
        if not tc or not tc.get("enabled") or not (tc.get("templates") or []):
            return None
        return tc

    # ---- 投递计划 / 渲染 ----
    def _build_plan_items(
        self,
        tc: dict | None,
        msg: InboundMessage,
        card_image: bytes | None,
        batches: list[tuple[list[str], bool]],
    ) -> list[dict]:
        """按目标构建可 JSON 序列化的投递计划项（失败缓存 payload / 重试共用）。

        - 模板卡路径：逐模板按 name 查 config.templates，缺失/空 blocks → warning 跳过；
          有效项 {"kind": "template", "tpl": 模板快照}。
        - 默认路径：每批 {"kind": "default", "card_image": bool, "media": [...], "with_text": bool}。
        """
        if tc:
            items: list[dict] = []
            for name in tc.get("templates") or []:
                tpl = next(
                    (t for t in (self.config.get("templates") or []) if t.get("name") == name),
                    None,
                )
                blocks = (tpl or {}).get("blocks")
                if not tpl or not isinstance(blocks, list) or not blocks:
                    logger.warning(f"[dyf] 模板卡「{name}」缺失或空，跳过")
                    continue
                items.append({"kind": "template", "tpl": copy.deepcopy(tpl)})
            return items
        return [
            {
                "kind": "default",
                "card_image": bool(card_image is not None and is_first),
                "media": list(media_slice),
                "with_text": bool(is_first),
            }
            for media_slice, is_first in batches
        ]

    def _render_item(
        self,
        item: dict,
        msg: InboundMessage,
        card_image: bytes | None,
    ) -> list[MessageChain]:
        """按计划项渲染消息链列表（统一为 list；None/空过滤）。"""
        if item.get("kind") == "template":
            return list(self.builder.build_template_chains(item["tpl"], msg) or [])
        chains = self.builder.build_chain(
            msg,
            card_image if item.get("card_image") else None,
            item.get("media") or [],
            with_text=bool(item.get("with_text", True)),
        )
        if chains is None:
            return []
        return [c for c in (chains if isinstance(chains, list) else [chains]) if c is not None]

    def _template_chains(self, tc: dict | None, msg: InboundMessage) -> list[MessageChain]:
        """模板卡替换（兼容入口）：入参为模板卡实体 {enabled, templates}，
        逐模板按 name 查 config.templates，按模板 msg_type 分派由 builder.build_template_chains 内聚：
        media→媒体组件链；markdown→_chains_from_markdown；plain→Plain；模板缺失/空→跳过+告警。"""
        if not tc or not tc.get("enabled") or not (tc.get("templates") or []):
            return []
        items = self._build_plan_items(tc, msg, None, [])
        chains: list[MessageChain] = []
        for item in items:
            chains.extend(self._render_item(item, msg, None))
        return chains

    async def _deliver_target(
        self,
        msg: InboundMessage,
        route: Route | None,
        target: str,
        card_image: bytes | None,
        batches: list[tuple[list[str], bool]],
    ) -> _TargetResult:
        """单目标投递：模板卡或默认分批计划 → 逐项逐链发送；某链失败写失败缓存并停止该目标后续发送。"""
        result = _TargetResult(target=target)
        # 命中路由名（默认组无路由 → 'default'）；连接级模板卡按 route.tgt_cards[target] 查实体
        name = route.name if route else "default"
        # qq_official 仅群聊：发送前跳过私聊目标（官方机器人私聊主动消息受限）
        if not is_qq_official_group_target(target):
            logger.warning(f"[dyf] 跳过 qq_official 私聊目标: {target}")
            result.skipped = True
            return result
        logger.info(f"[dyf] 命中路由 {name} -> {target}")
        if target in self._in_flight:
            result.skipped = True
            return result
        self._in_flight.add(target)
        try:
            tc = self._route_tcard(route, target)
            items = self._build_plan_items(tc, msg, card_image, batches)
            for i, item in enumerate(items):
                chains = self._render_item(item, msg, card_image)
                failed = False
                for j, chain in enumerate(chains):
                    ok, err = await self.sender.send(target, chain)
                    if ok:
                        result.ok += 1
                        logger.info(f"[dyf] 转发成功 -> {target} ({msg.type.value})")
                        continue
                    result.fail += 1
                    result.errors.append(err)
                    # 投递配方：本项跳过已成功的 j 条链，后续项原样保留（JSON 可序列化）
                    payload = {
                        "version": 1,
                        "items": [dict(item, skip=j)] + [dict(x) for x in items[i + 1 :]],
                    }
                    self.cache.add_failed(target, msg.to_dict(), payload=payload)
                    logger.warning(f"[dyf] 转发失败入缓存 -> {target}: {err}")
                    failed = True
                    break
                if failed:
                    break  # 本项失败，后续项/批次不再发（避免重发部分成功）
            # 每 target 一条搬运记录（合并批结果；图集分批不产生多条）
            self.tracker.add_record(
                ts=int(time.time()),
                msg_type=msg.type.value,
                peer=msg.peer_id,
                target=target,
                ok=result.ok > 0,
                error="; ".join(result.errors),
            )
        finally:
            self._in_flight.discard(target)
        return result

    async def handle(self, msg: InboundMessage) -> DeliveryReport:
        # 阶段 1：准入判定
        reason = self._admission_drop(msg)
        if reason:
            self._log_drop(msg, reason)
            return DeliveryReport(dropped_reason=reason)
        # 阶段 2：去重
        if self.dedup_enabled and self.cache.seen(self._dedup_key(msg)):
            logger.debug(f"[dyf] 去重跳过(deduped): {msg.message_id}")
            return DeliveryReport(dropped_reason="deduped")
        # 去重后才记录发石者：抖音推两帧（视频卡/图集，server_message_id 不同）
        # 第二帧被去重拦，不应计入明细（否则明细两份、转发一份）
        self.tracker.add_sender(msg)
        # 阶段 3：限流
        if not self.rate.allow(msg.group_id or msg.peer_id):
            logger.warning(f"[dyf] 限流跳过(rate_limited): conv={msg.group_id or msg.peer_id}")
            return DeliveryReport(dropped_reason="rate_limited")

        # 阶段 4：路由解析
        targets = self._resolve_targets(msg)
        if not targets:
            logger.info(
                f"[dyf] 无匹配路由，跳过(no_route): type={msg.type} conv_type={msg.conversation_type} group_id={msg.group_id} peer_id={msg.peer_id} "
                f"routes={[{'name': r.name, 'types': sorted(map(str, r.types)), 'senders': sorted(r.senders_include), 'groups': sorted(r.groups_include), 'targets': r.all_targets()} for r in self.router.routes]}"
            )
            return DeliveryReport(dropped_reason="no_route")

        # 阶段 5：构建上下文（卡片图只算一次；媒体按 max_media_per_batch 分批，正文/卡片只进首批）
        card_image = None
        if self.card_enabled and msg.type in (MessageType.VIDEO_CARD, MessageType.IMAGE):
            import asyncio

            card_image = await asyncio.to_thread(render_card_safe, msg)

        batch = self.max_media_per_batch
        batches: list[tuple[list[str], bool]] = []
        if batch > 0 and len(msg.media_urls) > batch:
            for i in range(0, len(msg.media_urls), batch):
                batches.append((msg.media_urls[i : i + batch], i == 0))
        else:
            batches.append((list(msg.media_urls), True))

        # 阶段 6：逐目标投递
        ok_count = 0
        fail_count = 0
        fail_errors: list[str] = []
        for route, target in targets:
            res = await self._deliver_target(msg, route, target, card_image, batches)
            ok_count += res.ok
            fail_count += res.fail
            for err in res.errors:
                fail_errors.append(f"{target}: {err}")

        # delivery 结果收口：至少一成功判定，全失败才告警（部分成功不误报）
        if ok_count == 0 and fail_count:
            summary = "; ".join(fail_errors)
            logger.warning(
                f"[dyf] 全部转发失败 {fail_count}/{len(targets)}: {summary}"
            )
            await self.alert.notify(
                f"抖音转发全部失败 {fail_count}/{len(targets)}: {summary}"
            )
        elif fail_count:
            logger.info(f"[dyf] 部分转发成功 {ok_count}/{len(targets)}，失败 {fail_count}")

        return DeliveryReport(
            ok_count=ok_count,
            fail_count=fail_count,
            fail_errors=fail_errors,
            targets=[t for _, t in targets],
        )

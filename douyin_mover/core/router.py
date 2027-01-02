"""路由：按规则顺序匹配消息，展开成「规则 + 目标」命中列表（纯逻辑）。

借鉴要点（见设计文档第九节）：
- 命中要能解释：返回的 RouteHit 带命中原因（按来源 / 按类型 / 兜底），
  活动记录直接引用，方便排查「为什么发到这里」。
- 同一规则里重复写的同一目标只算一次，避免重复发送。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import IncomingMessage, Route, TargetRef

_SOURCE_LABELS = {"private": "私聊", "group": "群聊"}


@dataclass(frozen=True)
class RouteHit:
    route: Route
    target: TargetRef
    used_fallback: bool = False
    matched: tuple[str, ...] = ()  # 命中的条件中文名，如 ("来源", "类型")

    @property
    def reason(self) -> str:
        """命中原因（普通中文，写进活动记录）。"""
        kind = "兜底规则" if self.used_fallback else "规则"
        by = "、".join(self.matched) if self.matched else "全部消息"
        return f"{kind}「{self.route.name}」命中（按{by}）"


def matched_conditions(route: Route, msg: IncomingMessage) -> list[str] | None:
    """返回命中的条件中文名；不匹配返回 None。空条件 = 全部消息，返回空列表。"""
    match = route.match
    matched: list[str] = []
    if match.sources:
        # id 为空 = 这一类全部（所有私聊 / 所有群聊）
        ok = any(s.kind == msg.source.kind and (not s.id or s.id == msg.source.chat_id) for s in match.sources)
        if not ok:
            return None
        matched.append("来源")
    if match.types:
        if msg.kind not in match.types:
            return None
        matched.append("类型")
    include = [k for k in (match.keywords_include or []) if str(k or "").strip()]
    exclude = [k for k in (match.keywords_exclude or []) if str(k or "").strip()]
    if include or exclude:
        # 只看消息文字（正文 / 标题 / 链接），不区分大小写
        haystack = "\n".join([msg.text or "", msg.title or "", msg.link or ""]).lower()
        if include and not any(str(k).strip().lower() in haystack for k in include):
            return None
        if exclude and any(str(k).strip().lower() in haystack for k in exclude):
            return None
        matched.append("关键词")
    return matched


def match_route(route: Route, msg: IncomingMessage) -> bool:
    """规则是否匹配这条消息（不看 enabled / targets，由调用方保证）。"""
    return matched_conditions(route, msg) is not None


def _unique_targets(targets: list[TargetRef]) -> list[TargetRef]:
    seen: set[tuple[str, str, str]] = set()
    out: list[TargetRef] = []
    for t in targets or []:
        key = (t.adapter_id, t.kind, t.target_id)
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


def resolve(msg: IncomingMessage, routes: list[Route]) -> list[RouteHit]:
    """按顺序命中所有普通规则并展开目标；普通规则都没命中时再尝试兜底规则。

    - 停用规则、没有目标的规则跳过；
    - 多命中：一条消息可以命中多条普通规则；
    - 兜底规则（fallback=True）：仅当普通规则一个都没命中时才生效；
    - 同一规则里重复写的同一目标只展开一次。
    """
    hits: list[RouteHit] = []
    fallback_hits: list[RouteHit] = []
    for route in routes or []:
        if not route.enabled or not route.targets:
            continue
        matched = matched_conditions(route, msg)
        if matched is None:
            continue
        bucket = fallback_hits if route.fallback else hits
        for target in _unique_targets(route.targets):
            bucket.append(
                RouteHit(route=route, target=target, used_fallback=route.fallback, matched=tuple(matched))
            )
    return hits if hits else fallback_hits


def explain(msg: IncomingMessage, routes: list[Route]) -> str:
    """一句话说明这条消息会被发到哪里（没有命中时说明原因）。"""
    hits = resolve(msg, routes)
    if not hits:
        return "没有规则命中这条消息"
    parts: list[str] = []
    seen: set[str] = set()
    for hit in hits:
        if hit.reason in seen:
            continue
        seen.add(hit.reason)
        parts.append(hit.reason)
    return "；".join(parts)


def source_label(source_kind: str) -> str:
    return _SOURCE_LABELS.get(source_kind, source_kind)

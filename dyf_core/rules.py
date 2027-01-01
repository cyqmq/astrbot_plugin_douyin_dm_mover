"""规则抽象与内置规则。对齐 sowing_discord 的 Rule.evaluate()->bool 模式。"""
from __future__ import annotations

from abc import ABC, abstractmethod

from dyf_core.model import InboundMessage, MessageType


class BaseRule(ABC):
    """全局门规则：evaluate 返回 False 则丢弃该消息。"""

    def __init__(self, name: str):
        self.name = name

    @abstractmethod
    def evaluate(self, msg: InboundMessage) -> bool:
        raise NotImplementedError


class MessageTypeRule(BaseRule):
    """按消息类型开关（来源 + 类型维度）。"""

    def __init__(self, enabled_types: set[MessageType]):
        super().__init__("MessageTypeRule")
        self.enabled_types = enabled_types

    def evaluate(self, msg: InboundMessage) -> bool:
        return msg.type in self.enabled_types


class KeywordFilterRule(BaseRule):
    """命中关键词（如广告/无关词）则丢弃。空列表不过滤。"""

    def __init__(self, keywords: list[str] | None = None):
        super().__init__("KeywordFilterRule")
        self.keywords = [k.lower() for k in (keywords or []) if k]

    def evaluate(self, msg: InboundMessage) -> bool:
        if not self.keywords:
            return True
        hay = (msg.text or "").lower()
        return not any(k in hay for k in self.keywords)


class ComposeRule(BaseRule):
    """AND 组合多个规则。"""

    def __init__(self, rules: list[BaseRule]):
        super().__init__("ComposeRule")
        self.rules = rules

    def evaluate(self, msg: InboundMessage) -> bool:
        return all(r.evaluate(msg) for r in self.rules)


def _parse_sender_list(value) -> set[str]:
    """解析发送者名单配置：支持逗号分隔字符串或 list；去首尾空白、去空项。"""
    if isinstance(value, str):
        raw = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        return set()
    return {str(x).strip() for x in raw if str(x).strip()}


def _sender_candidates(msg: InboundMessage) -> set[str]:
    """候选 uid：sender_id 与 peer_id（去空、去重）。"""
    out: set[str] = set()
    for v in (msg.sender_id, msg.peer_id):
        s = str(v).strip() if v is not None else ""
        if s:
            out.add(s)
    return out


class SenderBlacklistRule(BaseRule):
    """发送者黑名单：候选 uid（sender_id/peer_id）任一命中则丢弃（evaluate=False）。"""

    def __init__(self, blacklist=None):
        super().__init__("SenderBlacklistRule")
        self.blacklist = _parse_sender_list(blacklist)

    def evaluate(self, msg: InboundMessage) -> bool:
        if not self.blacklist:
            return True
        return not (_sender_candidates(msg) & self.blacklist)


class SenderWhitelistRule(BaseRule):
    """发送者白名单：名单非空时要求候选 uid（sender_id/peer_id）至少一个在名单内。
    空白名单 = 不限制（放行）。"""

    def __init__(self, whitelist=None):
        super().__init__("SenderWhitelistRule")
        self.whitelist = _parse_sender_list(whitelist)

    def evaluate(self, msg: InboundMessage) -> bool:
        if not self.whitelist:
            return True
        return bool(_sender_candidates(msg) & self.whitelist)

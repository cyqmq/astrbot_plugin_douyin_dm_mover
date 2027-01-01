"""rules.py 单测：消息类型 / 关键词过滤 / 组合规则 / 发送者黑白名单。"""
from __future__ import annotations

from dyf_core.model import MessageType
from dyf_core.rules import (
    ComposeRule,
    KeywordFilterRule,
    MessageTypeRule,
    SenderBlacklistRule,
    SenderWhitelistRule,
)
from tests.helpers import make_msg


# ---- 既有规则（行为保持不变）----
def test_message_type_rule():
    rule = MessageTypeRule({MessageType.TEXT})
    assert rule.evaluate(make_msg(type=MessageType.TEXT)) is True
    assert rule.evaluate(make_msg(type=MessageType.IMAGE)) is False


def test_keyword_filter_empty_allows():
    assert KeywordFilterRule().evaluate(make_msg(text="anything")) is True
    assert KeywordFilterRule([]).evaluate(make_msg(text="anything")) is True


def test_keyword_filter_case_insensitive():
    rule = KeywordFilterRule(["Ad", "广告"])
    assert rule.evaluate(make_msg(text="please buy this AD now")) is False
    assert rule.evaluate(make_msg(text="这是一条广告消息")) is False
    assert rule.evaluate(make_msg(text="普通聊天内容")) is True
    assert rule.evaluate(make_msg(text=None)) is True


def test_compose_rule_requires_all_rules():
    compose = ComposeRule(
        [
            KeywordFilterRule(["广告"]),
            SenderBlacklistRule("2001"),
        ]
    )
    # peer_id 也参与候选，这里显式设为 2002 避免默认 2001 命中黑名单
    assert compose.evaluate(make_msg(text="正常", sender_id="2002", peer_id="2002")) is True
    assert compose.evaluate(make_msg(text="广告", sender_id="2002", peer_id="2002")) is False
    assert compose.evaluate(make_msg(text="正常", sender_id="2001", peer_id="2002")) is False
    assert ComposeRule([]).evaluate(make_msg()) is True


# ---- 发送者黑名单 ----
def test_sender_blacklist_string_and_list_input():
    rule_str = SenderBlacklistRule(" 3001 , , 3002 ")
    assert rule_str.blacklist == {"3001", "3002"}
    # sender_id 命中
    assert rule_str.evaluate(make_msg(sender_id="3001", peer_id="2001")) is False
    # peer_id 命中同样拦截
    assert rule_str.evaluate(make_msg(sender_id="2001", peer_id="3002")) is False
    assert rule_str.evaluate(make_msg(sender_id="2001", peer_id="2001")) is True

    rule_list = SenderBlacklistRule([" 3001", "", "3002 "])
    assert rule_list.blacklist == {"3001", "3002"}
    assert rule_list.evaluate(make_msg(sender_id="3002")) is False


def test_sender_blacklist_empty_allows():
    for raw in (None, "", " , ", [], ["", "  "]):
        rule = SenderBlacklistRule(raw)
        assert rule.blacklist == set()
        assert rule.evaluate(make_msg()) is True


def test_sender_blacklist_group_chat_candidates():
    # 群聊：sender_id 为群成员、peer_id 可能是群/对端，任一命中即拦截
    msg = make_msg(
        conversation_type=2, group_id="9001", sender_id="3001", peer_id="9001"
    )
    assert SenderBlacklistRule(["3001"]).evaluate(msg) is False
    assert SenderBlacklistRule(["9001"]).evaluate(msg) is False
    assert SenderBlacklistRule(["7777"]).evaluate(msg) is True


# ---- 发送者白名单 ----
def test_sender_whitelist_empty_allows():
    for raw in (None, "", " , ", [], [" "]):
        rule = SenderWhitelistRule(raw)
        assert rule.whitelist == set()
        assert rule.evaluate(make_msg()) is True


def test_sender_whitelist_requires_candidate_hit():
    rule = SenderWhitelistRule("2001, 3001")
    assert rule.evaluate(make_msg(sender_id="2001", peer_id="2001")) is True
    # 群聊：sender_id（群成员）命中即放行
    assert rule.evaluate(
        make_msg(
            conversation_type=2, group_id="9001", sender_id="3001", peer_id="9001"
        )
    ) is True
    # peer_id 命中同样放行
    assert rule.evaluate(make_msg(sender_id="8888", peer_id="2001")) is True
    assert rule.evaluate(make_msg(sender_id="8888", peer_id="8888")) is False


def test_sender_whitelist_list_input_and_trim():
    rule = SenderWhitelistRule([" 2001 ", "", "3001"])
    assert rule.whitelist == {"2001", "3001"}
    assert rule.evaluate(make_msg(sender_id="2001", peer_id="2001")) is True
    assert rule.evaluate(make_msg(sender_id="9999", peer_id="9999")) is False


def test_sender_rules_empty_candidates():
    msg = make_msg(sender_id=None, peer_id=None)
    assert SenderBlacklistRule("2001").evaluate(msg) is True
    assert SenderWhitelistRule("2001").evaluate(msg) is False


def test_sender_rules_trim_candidate_and_case_sensitive():
    rule = SenderWhitelistRule(["abc"])
    assert rule.evaluate(make_msg(sender_id=" abc ", peer_id=None)) is True
    assert rule.evaluate(make_msg(sender_id="ABC", peer_id=None)) is False


def test_sender_blacklist_and_whitelist_both_pass_when_no_conflict():
    msg = make_msg(sender_id="2001", peer_id="2001")
    assert SenderBlacklistRule("3001").evaluate(msg) is True
    assert SenderWhitelistRule("2001,3001").evaluate(msg) is True

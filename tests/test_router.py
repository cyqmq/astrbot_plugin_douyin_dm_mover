"""router.py 单元测试：路由匹配、解析器与旧 template_card 迁移。"""
from __future__ import annotations

import pytest

from tests.helpers import MessageType, make_msg
from dyf_core.router import Route, RouteResolver, _migrate_tgt_cards


def _group_msg(**overrides):
    """构造一条群聊消息：group_id=8888，发送者 peer_id=5002。"""
    data = {
        "conversation_id": "8888",
        "conversation_type": 2,
        "group_id": "8888",
        "peer_id": "5002",
        "sender_id": "5002",
    }
    data.update(overrides)
    return make_msg(**data)


def _chat_msg(**overrides):
    """构造一条单聊消息：peer_id=2001。"""
    return make_msg(**overrides)


class TestRouteMatches:
    def test_types_hit_and_miss(self):
        route = Route(name="r", types={MessageType.TEXT})
        assert route.matches(_chat_msg(type=MessageType.TEXT)) is True
        assert route.matches(_chat_msg(type=MessageType.IMAGE)) is False

    def test_types_miss_blocks_even_if_sender_matches(self):
        route = Route(name="r", types={MessageType.IMAGE}, senders_include={"2001"})
        assert route.matches(_chat_msg(type=MessageType.TEXT)) is False

    def test_empty_types_matches_any_type(self):
        route = Route(name="r")
        for mtype in MessageType:
            assert route.matches(_chat_msg(type=mtype)) is True

    def test_single_chat_senders_include_hit_and_miss(self):
        hit = Route(name="r", senders_include={"2001"})
        miss = Route(name="r", senders_include={"9999"})
        assert hit.matches(_chat_msg(peer_id="2001")) is True
        assert miss.matches(_chat_msg(peer_id="2001")) is False

    def test_single_chat_senders_include_with_none_peer(self):
        route = Route(name="r", senders_include={"2001"})
        assert not route.matches(_chat_msg(peer_id=None))

    def test_single_chat_with_groups_include_never_matches(self):
        route = Route(name="r", groups_include={"8888"})
        assert route.matches(_chat_msg(peer_id="2001")) is False
        # 即使单聊 peer_id 恰好等于配置的群号也不匹配
        assert route.matches(_chat_msg(peer_id="8888")) is False

    def test_single_chat_no_filter_matches(self):
        assert Route(name="r").matches(_chat_msg()) is True

    def test_group_groups_include_hit_and_miss(self):
        hit = Route(name="r", groups_include={"8888"})
        miss = Route(name="r", groups_include={"9999"})
        assert hit.matches(_group_msg()) is True
        assert miss.matches(_group_msg()) is False

    def test_group_senders_include_matches_peer_id_sender(self):
        hit = Route(name="r", senders_include={"5002"})
        miss = Route(name="r", senders_include={"2001"})
        assert hit.matches(_group_msg(peer_id="5002", sender_id="5002")) is True
        assert miss.matches(_group_msg(peer_id="5002", sender_id="5002")) is False

    def test_group_without_filters_matches(self):
        assert Route(name="r").matches(_group_msg()) is True

    def test_group_groups_include_takes_precedence_over_senders_include(self):
        # 两者都配置时，当前实现先判定 groups_include
        route = Route(name="r", groups_include={"9999"}, senders_include={"5002"})
        assert route.matches(_group_msg(group_id="8888", peer_id="5002")) is False
        route_hit = Route(name="r", groups_include={"8888"}, senders_include={"2001"})
        assert route_hit.matches(_group_msg(group_id="8888", peer_id="5002")) is True

    def test_all_targets_priority(self):
        assert Route(name="r").all_targets() == []
        assert Route(name="r", target="legacy").all_targets() == ["legacy"]
        assert Route(name="r", target="legacy", targets=["a", "b"]).all_targets() == ["a", "b"]
        # targets 为空列表时回退 target
        assert Route(name="r", target="legacy", targets=[]).all_targets() == ["legacy"]


class TestRouteResolver:
    def test_resolve_multi_hit_in_order_and_all_targets(self):
        resolver = RouteResolver(
            [
                {"name": "first", "targets": ["t1", "t2"], "match": {"types": ["text"]}},
                {"name": "second", "target": "t3", "match": {"senders_include": ["2001"]}},
                {"name": "third", "target": "t4", "match": {"types": ["image"]}},
            ]
        )
        hits = resolver.resolve(_chat_msg(type=MessageType.TEXT, peer_id="2001"))
        assert [(r.name, t) for r, t in hits] == [
            ("first", "t1"),
            ("first", "t2"),
            ("second", "t3"),
        ]

    def test_targets_takes_priority_over_legacy_target(self):
        resolver = RouteResolver(
            [{"name": "r", "target": "legacy", "targets": ["new1", "new2"]}]
        )
        hits = resolver.resolve(_chat_msg())
        assert [t for _, t in hits] == ["new1", "new2"]
        route = resolver.routes[0]
        assert route.targets == ["new1", "new2"]
        assert route.target == "legacy"
        assert route.all_targets() == ["new1", "new2"]

    def test_legacy_target_only(self):
        resolver = RouteResolver([{"name": "r", "target": "qq:group:1"}])
        hits = resolver.resolve(_chat_msg())
        assert [(r.name, t) for r, t in hits] == [("r", "qq:group:1")]

    def test_route_without_any_target_is_ignored(self):
        resolver = RouteResolver(
            [
                {"name": "no-target", "match": {}},
                {"name": "empty-targets", "target": "", "targets": []},
                "not-a-dict",
                {"name": "ok", "target": "t1"},
            ]
        )
        assert [r.name for r in resolver.routes] == ["ok"]
        assert [(r.name, t) for r, t in resolver.resolve(_chat_msg())] == [("ok", "t1")]

    def test_empty_route_table_is_falsy(self):
        assert not RouteResolver()
        assert not RouteResolver([])
        assert not RouteResolver(None)
        assert not RouteResolver([{"name": "ignored"}])
        assert RouteResolver([{"name": "r", "target": "t"}])

    def test_empty_route_table_resolve_returns_empty_list(self):
        assert RouteResolver().resolve(_chat_msg()) == []
        assert RouteResolver([]).resolve(_chat_msg()) == []

    def test_resolve_miss_returns_empty_list(self):
        resolver = RouteResolver(
            [
                {"name": "img", "target": "t1", "match": {"types": ["image"]}},
                {"name": "sender", "target": "t2", "match": {"senders_include": ["9999"]}},
            ]
        )
        assert resolver.resolve(_chat_msg(type=MessageType.TEXT, peer_id="2001")) == []

    def test_template_cards_parsed_to_dict(self):
        resolver = RouteResolver(
            [],
            [
                {"id": "tc1", "enabled": False, "templates": ["a", "", "b"]},
                {"id": "tc2"},
                {"templates": ["no-id"]},
                "bad-item",
            ],
        )
        assert resolver.template_cards == {
            "tc1": {"enabled": False, "templates": ["a", "b"]},
            "tc2": {"enabled": True, "templates": []},
        }

    def test_tgt_cards_invalid_references_dropped_valid_kept(self):
        resolver = RouteResolver(
            [
                {
                    "name": "r",
                    "targets": ["t1", "t2"],
                    "tgt_cards": {
                        "t1": "tc1",
                        "t2": "missing",
                        "t3": "",
                        "t4": None,
                    },
                }
            ],
            [{"id": "tc1", "enabled": True, "templates": ["x"]}],
        )
        assert resolver.routes[0].tgt_cards == {"t1": "tc1"}

    def test_tgt_cards_non_dict_is_ignored(self):
        resolver = RouteResolver(
            [{"name": "r", "target": "t1", "tgt_cards": ["tc1"]}],
            [{"id": "tc1", "templates": ["x"]}],
        )
        assert resolver.routes[0].tgt_cards == {}

    def test_match_sets_filter_none_and_blank(self):
        # 回归：None 与空白不应进入匹配集合（尤其不能变成 "None"）
        resolver = RouteResolver(
            [
                {
                    "name": "r",
                    "target": "t1",
                    "match": {
                        "senders_include": [None, "", "   ", " 2002 ", 2001],
                        "groups_include": [None, "  ", " 8888 "],
                    },
                }
            ]
        )
        route = resolver.routes[0]
        assert route.senders_include == {"2001", "2002"}
        assert route.groups_include == {"8888"}
        assert "None" not in route.senders_include

    def test_invalid_types_ignored_and_sets_stringified(self):
        resolver = RouteResolver(
            [
                {
                    "name": "r",
                    "target": "t1",
                    "match": {
                        "types": ["text", "bogus"],
                        "senders_include": [2001, "", "2002"],
                        "groups_include": [8888, ""],
                    },
                }
            ]
        )
        route = resolver.routes[0]
        assert route.types == {MessageType.TEXT}
        assert route.senders_include == {"2001", "2002"}
        assert route.groups_include == {"8888"}


class TestMigrateTgtCards:
    def test_migrates_legacy_template_card_to_entity_and_all_targets(self):
        legacy = {"enabled": True, "templates": ["a", "b"]}
        config = {
            "routes": [
                {"name": "r", "targets": ["qq:group:1", "qq:group:2"], "template_card": legacy}
            ],
            "template_cards": [],
        }
        _migrate_tgt_cards(config)
        assert config["template_cards"] == [
            {"id": "tcard1", "enabled": True, "templates": ["a", "b"]}
        ]
        route = config["routes"][0]
        assert route["tgt_cards"] == {"qq:group:1": "tcard1", "qq:group:2": "tcard1"}
        # 旧字段保留作为迁移源
        assert route["template_card"] == legacy

    def test_legacy_target_and_default_enabled(self):
        config = {
            "routes": [{"name": "r", "target": "legacy-target", "template_card": {"templates": ["x"]}}]
        }
        _migrate_tgt_cards(config)
        assert config["template_cards"] == [
            {"id": "tcard1", "enabled": True, "templates": ["x"]}
        ]
        assert config["routes"][0]["tgt_cards"] == {"legacy-target": "tcard1"}

    def test_enabled_false_preserved(self):
        config = {
            "routes": [
                {
                    "name": "r",
                    "target": "t1",
                    "template_card": {"enabled": False, "templates": ["x"]},
                }
            ],
            "template_cards": [],
        }
        _migrate_tgt_cards(config)
        assert config["template_cards"][0]["enabled"] is False

    def test_idempotent_second_call_no_new_entity_or_overwrite(self):
        config = {
            "routes": [
                {"name": "r", "targets": ["t1", "t2"], "template_card": {"templates": ["a"]}}
            ],
            "template_cards": [],
        }
        _migrate_tgt_cards(config)
        cards_snapshot = [dict(c) for c in config["template_cards"]]
        route_snapshot = dict(config["routes"][0])
        _migrate_tgt_cards(config)
        assert len(config["template_cards"]) == 1
        assert config["template_cards"] == cards_snapshot
        assert config["routes"][0] == route_snapshot
        assert config["routes"][0]["tgt_cards"] == {"t1": "tcard1", "t2": "tcard1"}

    def test_existing_tgt_cards_not_overwritten(self):
        config = {
            "routes": [
                {
                    "name": "r",
                    "targets": ["t1"],
                    "tgt_cards": {"t1": "custom"},
                    "template_card": {"templates": ["x"]},
                }
            ],
            "template_cards": [{"id": "custom", "templates": ["y"]}],
        }
        _migrate_tgt_cards(config)
        assert config["template_cards"] == [{"id": "custom", "templates": ["y"]}]
        assert config["routes"][0]["tgt_cards"] == {"t1": "custom"}

    def test_without_template_card_no_change(self):
        config = {"routes": [{"name": "r", "target": "t1"}], "template_cards": []}
        _migrate_tgt_cards(config)
        assert config["routes"] == [{"name": "r", "target": "t1"}]
        assert config["template_cards"] == []

    @pytest.mark.parametrize(
        "template_card",
        [
            None,
            "bad",
            {},
            {"enabled": True},
            {"enabled": True, "templates": []},
            {"enabled": True, "templates": "not-a-list"},
        ],
    )
    def test_invalid_template_card_ignored(self, template_card):
        config = {
            "routes": [{"name": "r", "target": "t1", "template_card": template_card}],
            "template_cards": [],
        }
        _migrate_tgt_cards(config)
        assert config["template_cards"] == []
        assert "tgt_cards" not in config["routes"][0]

    def test_tcard_id_conflict_skips_sequence(self):
        config = {
            "routes": [
                {"name": "r1", "target": "t1", "template_card": {"templates": ["a"]}},
                {"name": "r2", "target": "t2", "template_card": {"templates": ["b"]}},
            ],
            "template_cards": [{"id": "tcard2", "templates": ["existing"]}],
        }
        _migrate_tgt_cards(config)
        assert [c["id"] for c in config["template_cards"]] == ["tcard2", "tcard3", "tcard4"]
        assert config["routes"][0]["tgt_cards"] == {"t1": "tcard3"}
        assert config["routes"][1]["tgt_cards"] == {"t2": "tcard4"}

    def test_multiple_routes_get_distinct_entities(self):
        config = {
            "routes": [
                {"name": "r1", "target": "t1", "template_card": {"templates": ["a"]}},
                {"name": "r2", "target": "t2", "template_card": {"templates": ["b"]}},
            ],
            "template_cards": [],
        }
        _migrate_tgt_cards(config)
        assert [c["id"] for c in config["template_cards"]] == ["tcard1", "tcard2"]
        assert config["routes"][0]["tgt_cards"] == {"t1": "tcard1"}
        assert config["routes"][1]["tgt_cards"] == {"t2": "tcard2"}

    def test_route_without_targets_does_not_create_orphan_entity(self):
        # 回归：旧 template_card 路由没有任何有效目标时不生成孤儿实体，且重复调用仍幂等
        config = {
            "routes": [
                {"name": "orphan", "template_card": {"enabled": True, "templates": ["a"]}},
                {
                    "name": "empty-targets",
                    "targets": [],
                    "target": "",
                    "template_card": {"templates": ["b"]},
                },
            ],
            "template_cards": [],
        }
        _migrate_tgt_cards(config)
        assert config["template_cards"] == []
        assert "tgt_cards" not in config["routes"][0]
        assert "tgt_cards" not in config["routes"][1]
        _migrate_tgt_cards(config)
        assert config["template_cards"] == []

    def test_orphan_legacy_route_skipped_without_consuming_sequence(self):
        config = {
            "routes": [
                {"name": "orphan", "template_card": {"templates": ["a"]}},
                {"name": "valid", "target": "t1", "template_card": {"templates": ["b"]}},
            ],
            "template_cards": [],
        }
        _migrate_tgt_cards(config)
        assert config["template_cards"] == [
            {"id": "tcard1", "enabled": True, "templates": ["b"]}
        ]
        assert "tgt_cards" not in config["routes"][0]
        assert config["routes"][1]["tgt_cards"] == {"t1": "tcard1"}
        _migrate_tgt_cards(config)
        assert len(config["template_cards"]) == 1

    def test_non_list_routes_returns_without_change(self):
        config = {"routes": "bad"}
        _migrate_tgt_cards(config)
        assert config == {"routes": "bad"}

        empty = {}
        _migrate_tgt_cards(empty)
        assert empty == {}

    def test_non_dict_route_items_skipped(self):
        config = {
            "routes": ["bad", {"name": "r", "target": "t1", "template_card": {"templates": ["a"]}}],
            "template_cards": [],
        }
        _migrate_tgt_cards(config)
        assert len(config["template_cards"]) == 1
        assert config["routes"][1]["tgt_cards"] == {"t1": "tcard1"}

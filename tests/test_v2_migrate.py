"""2.0 第 2 步验收：轻量转换层（旧规则 / 模板 / 模板卡 / 设置 → 2.0 数据 + 报告）。"""

from __future__ import annotations

import json
from datetime import datetime

from douyin_mover import migrate
from douyin_mover.core import defaults, renderer, validate
from douyin_mover.core.model import IncomingMessage, Source, TargetRef
from douyin_mover.core.templates import validate_templates


def make_legacy() -> dict:
    """一份贴近真实旧版的配置：扁平模板、data 风格模板、模板卡、多规则、被丢弃的设置。"""
    return {
        "qq_adapter_id": "aiocqhttp",
        "header_template": "[转发] {source} {peer_name} · {time}",
        "templates": [
            {
                "id": "default",
                "name": "默认模板",
                "blocks": [{"type": "text", "data": {"text": "[转发] {source} {peer_name} · {time}"}}],
                "for_media": False,
                "auto": True,
            },
            {
                "id": "tpl_flat",
                "name": "图文卡",
                "msg_type": "markdown",
                "blocks": [
                    {"id": "c1", "type": "text", "kind": "text", "label": "{source} · {peer_name} · {time}", "x": 0, "y": 0},
                    {"id": "c2", "type": "text", "kind": "title", "label": "{title}", "x": 0, "y": 44},
                    {"id": "c3", "type": "text", "kind": "desc", "label": "{desc}", "x": 0, "y": 88},
                    {"id": "c4", "type": "image", "kind": "image", "label": "", "x": 0, "y": 132},
                    {"id": "c5", "type": "button", "kind": "link", "label": "打开视频", "url": "{link}", "style": "primary", "x": 0, "y": 176},
                ],
            },
            {
                "id": "tpl_legacy",
                "name": "旧版卡片",
                "msg_type": "plain",
                "blocks": [
                    {"type": "heading", "data": {"title": "{title}", "body": "{desc}"}},
                    {"type": "image", "data": {"alt": "封面"}},
                    {"type": "button", "data": {}},
                ],
            },
            {"id": "tpl_empty", "name": "空模板", "blocks": [], "msg_type": "auto"},
        ],
        "template_cards": [
            {"id": "tc1", "enabled": True, "templates": ["图文卡"]},
            {"id": "tc2", "enabled": False, "templates": ["图文卡"]},
            {"id": "tc3", "enabled": True, "templates": ["不存在的模板"]},
        ],
        "routes": [
            {
                "name": "视频卡片 → 福利群",
                "targets": ["qq:group:111", "222"],
                "tgt_cards": {"qq:group:111": "tc1", "222": "tc1"},
                "match": {"types": ["video_card"], "senders_include": ["u1"]},
            },
            {
                "name": "群聊图片",
                "target": "aiocqhttp:GroupMessage:333",
                "match": {"types": ["image", "bogus"], "groups_include": ["g1"]},
            },
            {"name": "没有目标", "match": {}},
            {"name": "坏目标", "target": "not-a-target", "match": {}},
            {
                "name": "旧规则模板卡",
                "targets": ["aiocqhttp:GroupMessage:444"],
                "template_card": {"enabled": True, "templates": ["旧版卡片"]},
                "match": {},
            },
            {"name": "停用模板卡", "targets": ["555"], "tgt_cards": {"555": "tc2"}, "match": {}},
            {"name": "缺模板", "targets": ["666"], "tgt_cards": {"666": "tc3"}, "match": {}},
            {"name": "不存在的卡", "targets": ["777"], "tgt_cards": {"777": "ghost"}, "match": {}},
        ],
        "default_target_group": "999",
        "dedup_enabled": True,
        "dedup_window_seconds": 600,
        "rate_limit_global_enabled": True,
        "rate_limit_global_max_per_min": 40,
        "rate_limit_sender_enabled": False,
        "rate_limit_sender_max_per_min": 10,
        "retry_enabled": True,
        "retry_max_attempts": 5,
        "retry_interval_seconds": 1800,
        "frontier_recover_enabled": True,
        "frontier_recover_conversations": 30,
        "frontier_recover_messages": 20,
        "max_message_length": 1500,
        "max_media_per_batch": 0,
        "log_level": "warning",
        "alert_target": "123456",
        "keyword_filters": "广告,代购",
        "senders_blacklist": "u9",
        "card_enabled": True,
        "header_template": "[自定义] {peer_name}",
        "sources": {"douyin": {"enabled": True, "types": {"emoji": True, "voice": False, "text": True}}},
        "gateway_mode": "subprocess",
        "douyin_cookies": "sessionid=secret",
        "device_id": "dev-1",
        "draft": "{...}",
        "draft_layout": "{}",
    }


# ============================================================
# 纯转换：模板
# ============================================================


def test_convert_templates_basic():
    legacy = make_legacy()
    warnings: list[str] = []
    tpls, name_to_id = migrate.convert_templates(legacy, warnings)
    ids = [t["id"] for t in tpls]
    # 默认模板保留（旧 default 是 auto 模板，被跳过）；用户模板 2 个（空模板跳过）
    assert ids == ["default", "tpl_flat", "tpl_legacy"]
    assert name_to_id == {"图文卡": "tpl_flat", "旧版卡片": "tpl_legacy"}
    by_id = {t["id"]: t for t in tpls}
    assert by_id["default"]["name"] == "默认模板"
    assert by_id["tpl_flat"]["mode"] == "markdown"
    assert by_id["tpl_legacy"]["mode"] == "auto"  # plain → auto
    assert any("纯文本" in w and "旧版卡片" in w for w in warnings)
    assert any("空模板" in w for w in warnings)


def test_convert_templates_flat_blocks_preserved_and_valid():
    legacy = make_legacy()
    tpls, _ = migrate.convert_templates(legacy, [])
    flat = next(t for t in tpls if t["id"] == "tpl_flat")
    assert [b["kind"] for b in flat["blocks"]] == ["text", "title", "desc", "image", "link"]
    assert flat["blocks"][-1]["url"] == "{link}"
    assert validate_templates(tpls) == []
    # 渲染：正文/标题/按钮降级都出现
    tpl = flat
    msg = IncomingMessage(
        id="c1:m1",
        source=Source(kind="private", chat_id="u1", chat_name="阿明"),
        kind="video_card",
        text="视频文案",
        title="视频标题",
        link="https://www.douyin.com/video/1",
        ts=datetime(2027, 1, 1, 14, 32).timestamp(),
    )
    out = renderer.render_template(tpl, msg, markdown=True)
    assert out[0].text == "抖音 · 阿明 · 14:32\n\n# 视频标题\n\n视频文案"
    assert out[0].buttons[0].label == "打开视频"


def test_convert_templates_data_style_blocks():
    legacy = make_legacy()
    tpls, _ = migrate.convert_templates(legacy, [])
    old = next(t for t in tpls if t["id"] == "tpl_legacy")
    kinds = [b["kind"] for b in old["blocks"]]
    assert kinds == ["title", "text", "image", "link"]
    assert old["blocks"][0]["label"] == "{title}"
    assert old["blocks"][1]["label"] == "{desc}"
    assert old["blocks"][2]["label"] == "封面"
    assert old["blocks"][3] == {**old["blocks"][3], "label": "打开视频", "url": "{link}"}
    # 块 id 确定且唯一
    ids = [b["id"] for b in old["blocks"]]
    assert len(ids) == len(set(ids))


def test_convert_templates_all_data_block_types_and_unknown():
    legacy = {
        "templates": [
            {
                "id": "t",
                "name": "全类型",
                "msg_type": "auto",
                "blocks": [
                    {"type": "text", "data": {"text": "正文"}},
                    {"type": "source", "data": {}},
                    {"type": "peer_name", "data": {}},
                    {"type": "time", "data": {}},
                    {"type": "title", "data": {}},
                    {"type": "desc", "data": {}},
                    {"type": "link", "data": {}},
                    {"type": "image_url", "data": {}},
                    {"type": "media", "data": {"image": "https://x/1.png", "title": "标题", "desc": "描述"}},
                    {"type": "link", "data": {"text": "点我", "url": "https://x"}},
                    {"type": "divider", "data": {}},
                    {"type": "unknown_thing", "data": {}},
                    {"type": "text", "data": {"text": "   "}},
                    {"type": "video_url", "data": {}},
                ],
            }
        ]
    }
    warnings: list[str] = []
    tpls, _ = migrate.convert_templates(legacy, warnings)
    blocks = tpls[1]["blocks"]
    kinds = [b["kind"] for b in blocks]
    assert kinds == [
        "text",  # 正文
        "text",  # {source}
        "text",  # {peer_name}
        "text",  # {time}
        "text",  # {title}
        "desc",  # {desc}
        "text",  # {link}
        "image_url",  # {image_url}
        "image_url",  # media.image
        "title",
        "desc",
        "link",
        "divider",
        "video_url",
    ]
    assert blocks[1]["label"] == "{source}"
    assert blocks[7]["url"] == "{image_url}"
    assert blocks[8]["url"] == "https://x/1.png"
    assert blocks[11]["label"] == "点我"
    assert blocks[13]["url"] == "{video_url}"
    assert any("unknown_thing" in w for w in warnings)
    # 旧模板里按钮夹在中间：2.0 要求按钮置底，转换只提示不丢弃
    assert any("全类型" in w and "按钮必须位于所有其他积木之后" in w for w in warnings)
    assert any("按钮必须位于所有其他积木之后" in issue for issue in validate_templates(tpls))


def test_convert_templates_warns_when_converted_template_needs_adjustment():
    legacy = {
        "templates": [
            {
                "id": "bad",
                "name": "视频在中间",
                "blocks": [
                    {"id": "a", "type": "text", "kind": "text", "label": "前", "x": 0, "y": 0},
                    {"id": "b", "type": "image", "kind": "video", "label": "", "x": 0, "y": 44},
                    {"id": "c", "type": "text", "kind": "text", "label": "后", "x": 0, "y": 88},
                ],
            }
        ]
    }
    warnings: list[str] = []
    tpls, _ = migrate.convert_templates(legacy, warnings)
    assert any("视频在中间" in w and "需要调整" in w and "视频积木" in w for w in warnings)
    # 仍然保留模板（不因为需要调整就丢掉用户模板）
    assert [t["id"] for t in tpls] == ["default", "bad"]


def test_convert_templates_user_default_replaces_builtin_default():
    legacy = {
        "templates": [
            {
                "id": "default",
                "name": "我的默认",
                "msg_type": "markdown",
                "blocks": [{"id": "x", "type": "text", "kind": "text", "label": "自定义 {text}", "x": 0, "y": 0}],
            }
        ]
    }
    tpls, name_to_id = migrate.convert_templates(legacy, [])
    assert [t["id"] for t in tpls] == ["default"]
    assert tpls[0]["name"] == "我的默认"
    assert tpls[0]["mode"] == "markdown"
    assert tpls[0]["blocks"][0]["label"] == "自定义 {text}"
    assert name_to_id["我的默认"] == "default"


def test_convert_templates_duplicate_ids_and_names_and_for_media():
    legacy = {
        "templates": [
            {"id": "dup", "name": "同名", "blocks": [{"id": "a", "type": "text", "kind": "text", "label": "A", "x": 0, "y": 0}]},
            {"id": "dup", "name": "同名", "blocks": [{"id": "b", "type": "text", "kind": "text", "label": "B", "x": 0, "y": 0}]},
            {
                "id": "m",
                "name": "媒体头",
                "for_media": True,
                "blocks": [{"id": "c", "type": "text", "kind": "text", "label": "M", "x": 0, "y": 0}],
            },
        ]
    }
    warnings: list[str] = []
    tpls, name_to_id = migrate.convert_templates(legacy, warnings)
    ids = [t["id"] for t in tpls]
    assert ids == ["default", "dup", "dup_2", "m"]
    assert name_to_id["同名"] == "dup"  # 名称重复取第一个
    assert any("重复" in w and "dup_2" in w for w in warnings)
    assert any("同名" in w for w in warnings)
    assert any("媒体场景专用" in w for w in warnings)


# ============================================================
# 纯转换：规则
# ============================================================


def test_convert_routes():
    legacy = make_legacy()
    warnings: list[str] = []
    tpls, name_to_id = migrate.convert_templates(legacy, warnings)
    routes, target_count, fallback_count = migrate.convert_routes(legacy, name_to_id, warnings)
    by_id = {r["id"]: r for r in routes}
    assert [r["id"] for r in routes] == [
        "route_1",
        "route_2",
        "route_5",
        "route_6",
        "route_7",
        "route_8",
        "route_fallback",
    ]
    assert target_count == 8
    assert fallback_count == 1

    r1 = by_id["route_1"]
    assert r1["name"] == "视频卡片 → 福利群"
    assert r1["enabled"] is True
    assert r1["fallback"] is False
    assert r1["match"] == {"sources": [{"kind": "private", "id": "u1"}], "types": ["video_card"]}
    assert r1["targets"] == [
        {"adapter_id": "aiocqhttp", "kind": "group", "target_id": "111", "templates": ["tpl_flat"]},
        {"adapter_id": "aiocqhttp", "kind": "group", "target_id": "222", "templates": ["tpl_flat"]},
    ]

    r2 = by_id["route_2"]
    assert r2["match"] == {"sources": [{"kind": "group", "id": "g1"}], "types": ["image"]}
    assert r2["targets"] == [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "333", "templates": []}]

    # 旧版规则级 template_card → 所有目标共用
    r5 = by_id["route_5"]
    assert r5["targets"] == [
        {"adapter_id": "aiocqhttp", "kind": "group", "target_id": "444", "templates": ["tpl_legacy"]}
    ]

    # 停用卡 / 缺模板 / 不存在的卡 → 回退默认模板（空列表）
    for rid, tid in (("route_6", "555"), ("route_7", "666"), ("route_8", "777")):
        assert by_id[rid]["targets"][0]["templates"] == []
        assert by_id[rid]["targets"][0]["target_id"] == tid

    fb = by_id["route_fallback"]
    assert fb["fallback"] is True
    assert fb["match"] == {"sources": [], "types": []}
    assert fb["targets"] == [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "999", "templates": []}]

    joined = "\n".join(warnings)
    assert "规则「没有目标」没有目标，已跳过" in joined
    assert "规则「坏目标」的目标「not-a-target」无法识别" in joined
    assert "模板卡「tc2」已停用" in joined
    assert "模板卡「tc3」里的模板「不存在的模板」不存在" in joined
    assert "模板卡「ghost」不存在" in joined
    assert "消息类型「bogus」无法识别" in joined
    assert "senders_include 已按私聊好友来源转换" in joined

    # 转换结果必须通过 2.0 校验
    tpl_ids = {t["id"] for t in tpls}
    assert validate.validate_routes(routes, template_ids=tpl_ids, platform_ids={"aiocqhttp"}) == []


def test_convert_routes_multi_sources_and_dedupe_and_enabled():
    legacy = {
        "routes": [
            {
                "name": "多来源",
                "enabled": False,
                "targets": ["aiocqhttp:GroupMessage:1", "aiocqhttp:GroupMessage:1", "aiocqhttp:FriendMessage:2"],
                "match": {"senders_include": ["u1", "u2"], "groups_include": "g1,g2"},
            }
        ]
    }
    routes, target_count, fallback_count = migrate.convert_routes(legacy, {}, [])
    assert fallback_count == 0
    assert target_count == 2
    r = routes[0]
    assert r["enabled"] is False
    assert r["match"]["sources"] == [
        {"kind": "private", "id": "u1"},
        {"kind": "private", "id": "u2"},
        {"kind": "group", "id": "g1"},
        {"kind": "group", "id": "g2"},
    ]
    assert r["targets"] == [
        {"adapter_id": "aiocqhttp", "kind": "group", "target_id": "1", "templates": []},
        {"adapter_id": "aiocqhttp", "kind": "private", "target_id": "2", "templates": []},
    ]


def test_convert_routes_existing_tgt_cards_wins_over_legacy_template_card():
    legacy = {
        "template_cards": [{"id": "tc1", "enabled": True, "templates": ["T"]}],
        "templates": [{"id": "t1", "name": "T", "blocks": [{"id": "a", "type": "text", "kind": "text", "label": "x", "x": 0, "y": 0}]}],
        "routes": [
            {
                "name": "r",
                "targets": ["1"],
                "tgt_cards": {"1": "tc1"},
                "template_card": {"enabled": True, "templates": ["不存在的"]},
            }
        ],
    }
    warnings: list[str] = []
    _, name_to_id = migrate.convert_templates(legacy, warnings)
    routes, _, _ = migrate.convert_routes(legacy, name_to_id, warnings)
    assert routes[0]["targets"][0]["templates"] == ["t1"]


def test_convert_routes_invalid_default_target_and_empty():
    warnings: list[str] = []
    routes, count, fb = migrate.convert_routes({"default_target_group": "bad"}, {}, warnings)
    assert routes == [] and count == 0 and fb == 0
    assert any("默认目标群「bad」无法识别" in w for w in warnings)
    assert migrate.convert_routes({}, {}, []) == ([], 0, 0)
    assert migrate.convert_routes({"routes": "not-a-list"}, {}, []) == ([], 0, 0)


def test_parse_target_and_umo():
    cases = {
        "aiocqhttp:GroupMessage:123": ("aiocqhttp", "group", "123"),
        "aiocqhttp:FriendMessage:456": ("aiocqhttp", "private", "456"),
        "qq_official:group:789": ("qq_official", "group", "789"),
        "qq:group:321": ("aiocqhttp", "group", "321"),
        "654": ("aiocqhttp", "group", "654"),
    }
    for raw, (adapter, kind, tid) in cases.items():
        t = migrate.parse_target(raw, "aiocqhttp")
        assert t == TargetRef(adapter_id=adapter, kind=kind, target_id=tid), raw
    for bad in ("", "qq:group:abc", "a:b:c:d", "x:Channel:1", "abc", None):
        assert migrate.parse_target(bad, "aiocqhttp") is None, bad
    assert migrate.umo_of(TargetRef("aiocqhttp", "group", "1")) == "aiocqhttp:GroupMessage:1"
    assert migrate.umo_of(TargetRef("aiocqhttp", "private", "2")) == "aiocqhttp:FriendMessage:2"


# ============================================================
# 纯转换：设置与报告
# ============================================================


def test_convert_settings_mapping():
    legacy = make_legacy()
    warnings: list[str] = []
    settings, dropped, ignored = migrate.convert_settings(legacy, warnings)
    assert settings == {
        "dedupe_window_seconds": 600,
        "rate_limit_global_per_min": 40,
        "rate_limit_per_target_per_min": 0,  # 旧「按发送者限流」关闭 → 不限
        "retry_max_attempts": 5,
        "retry_backoff_seconds": [1800],
        "recovery_enabled": True,
        "recovery_conversations": 30,
        "recovery_messages": 20,
        "max_message_length": 1500,
        "max_media_per_batch": 30,  # 旧 0 = 不分批
        "log_level": "WARNING",
        "alert_target": "aiocqhttp:GroupMessage:123456",
    }
    assert validate.validate_settings(settings, template_ids={"default"}) == []
    assert any("1800 秒" in w for w in warnings)
    assert any("不分批" in w for w in warnings)

    joined = "\n".join(dropped)
    assert "keyword_filters" in joined
    assert "senders_blacklist" in joined
    assert "card_enabled" in joined
    assert "header_template" in joined and "自定义" in joined
    assert "sources.douyin.types" in joined and "表情开" in joined
    assert "gateway_mode" in joined

    # 工程配置不列在丢弃项里，只记键名
    assert "douyin_cookies" in ignored
    assert "device_id" in ignored
    assert "qq_adapter_id" not in ignored
    assert "routes" not in ignored
    assert "draft" not in ignored
    assert "header_template" not in ignored
    assert not any("secret" in line for line in dropped + ignored)


def test_convert_settings_disabled_switches_and_bad_values():
    legacy = {
        "dedup_enabled": False,
        "dedup_window_seconds": 300,
        "rate_limit_global_enabled": False,
        "retry_enabled": False,
        "retry_interval_seconds": 30,
        "max_media_per_batch": 99,
        "log_level": "VERBOSE",
        "alert_target": "bad target",
        "sources": {"douyin": {"types": {"text": False, "emoji": False, "voice": False}}},
    }
    warnings: list[str] = []
    settings, dropped, _ = migrate.convert_settings(legacy, warnings)
    assert settings["dedupe_window_seconds"] == 0
    assert settings["rate_limit_global_per_min"] == 0
    assert settings["retry_max_attempts"] == 1
    assert settings["retry_backoff_seconds"] == [30]
    assert settings["max_media_per_batch"] == 30
    assert "log_level" not in settings
    assert "alert_target" not in settings
    assert any("VERBOSE" in w for w in warnings)
    assert any("告警目标" in w for w in warnings)
    assert any("sources.douyin.types" in d and "文本关" in d for d in dropped)


def test_convert_legacy_report_counts():
    result = migrate.convert_legacy(make_legacy())
    r = result.report
    assert r.templates == 2
    assert r.routes == 6
    assert r.fallback_routes == 1
    assert r.targets == 8
    assert r.settings == 12
    assert r.migrated is False
    assert len(r.fingerprint) == 64
    # 输出可直接 JSON 序列化
    json.dumps(result.templates, ensure_ascii=False)
    json.dumps(result.routes, ensure_ascii=False)
    json.dumps(r.to_dict(), ensure_ascii=False)


def test_convert_legacy_is_deterministic_and_idempotent():
    legacy = make_legacy()
    a = migrate.convert_legacy(legacy)
    b = migrate.convert_legacy(legacy)
    assert a.templates == b.templates
    assert a.routes == b.routes
    assert a.settings == b.settings
    assert a.report.to_dict() == b.report.to_dict()
    # 输入不被修改
    assert legacy == make_legacy()


def test_convert_legacy_handles_garbage():
    for bad in (None, [], "x", 123):
        result = migrate.convert_legacy(bad)
        assert [t["id"] for t in result.templates] == ["default"]
        assert result.routes == []
        assert result.settings == {}
    result = migrate.convert_legacy({"templates": "nope", "routes": {"a": 1}, "template_cards": 5})
    assert [t["id"] for t in result.templates] == ["default"]
    assert result.routes == []


def test_convert_legacy_empty_default_template_still_valid():
    result = migrate.convert_legacy({})
    assert result.templates[0]["blocks"] == defaults.default_template().blocks
    assert validate_templates(result.templates) == []


# ============================================================
# 落盘：备份、只补空文件、不覆盖
# ============================================================


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _stamp(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y%m%d-%H%M%S")


def test_migrate_writes_files_and_backup(tmp_path):
    legacy = make_legacy()
    report = migrate.migrate_legacy(tmp_path, legacy, now=1767250000.0)
    assert report.migrated is True
    assert report.reason == "已转换旧数据"
    assert report.files == ["templates.json", "rules.json", "settings.json"]
    name = f"migration_backup_{_stamp(1767250000.0)}.json"
    assert report.backup.endswith(name)
    assert (tmp_path / name).exists()

    tpl_data = _read(tmp_path / "templates.json")
    assert tpl_data["version"] == 1
    assert [t["id"] for t in tpl_data["templates"]] == ["default", "tpl_flat", "tpl_legacy"]
    rules_data = _read(tmp_path / "rules.json")
    assert rules_data["version"] == 1
    assert [r["id"] for r in rules_data["routes"]][-1] == "route_fallback"
    settings_data = _read(tmp_path / "settings.json")
    assert settings_data["version"] == 1
    assert settings_data["settings"]["dedupe_window_seconds"] == 600

    backup = _read(tmp_path / f"migration_backup_{_stamp(1767250000.0)}.json")
    assert backup["legacy"] == legacy  # 原始快照原样保留
    assert backup["fingerprint"] == report.fingerprint

    saved_report = migrate.load_migration_report(tmp_path)
    assert saved_report is not None
    assert saved_report.migrated is True
    assert saved_report.routes == report.routes
    # 转换后的数据能直接通过 2.0 校验
    assert validate_templates(tpl_data["templates"]) == []
    assert validate.validate_routes(rules_data["routes"], template_ids={t["id"] for t in tpl_data["templates"]}) == []


def test_migrate_second_run_does_not_overwrite_or_duplicate(tmp_path):
    legacy = make_legacy()
    first = migrate.migrate_legacy(tmp_path, legacy, now=1767250000.0)
    snapshot = {name: (tmp_path / name).read_text(encoding="utf-8") for name in ("templates.json", "rules.json", "settings.json")}
    second = migrate.migrate_legacy(tmp_path, legacy, now=1767250100.0)
    assert second.migrated is False
    assert "无需重复转换" in second.reason
    assert second.files == []
    assert second.backup == first.backup
    for name, text in snapshot.items():
        assert (tmp_path / name).read_text(encoding="utf-8") == text
    assert len(list(tmp_path.glob("migration_backup_*.json"))) == 1


def test_migrate_reports_when_legacy_changed_but_data_exists(tmp_path):
    migrate.migrate_legacy(tmp_path, make_legacy(), now=1767250000.0)
    changed = make_legacy()
    changed["routes"] = changed["routes"][:1]
    report = migrate.migrate_legacy(tmp_path, changed, now=1767250200.0)
    assert report.migrated is False
    assert "旧数据与上次转换时不同" in report.reason
    # 仍然不覆盖
    assert len(_read(tmp_path / "rules.json")["routes"]) == 7


def test_migrate_fills_only_missing_files(tmp_path):
    legacy = make_legacy()
    migrate.migrate_legacy(tmp_path, legacy, now=1767250000.0)
    templates_before = (tmp_path / "templates.json").read_text(encoding="utf-8")
    (tmp_path / "rules.json").unlink()
    report = migrate.migrate_legacy(tmp_path, legacy, now=1767250300.0)
    assert report.migrated is True
    assert report.files == ["rules.json"]
    assert (tmp_path / "templates.json").read_text(encoding="utf-8") == templates_before
    assert (tmp_path / "rules.json").exists()
    assert report.backup.endswith(f"migration_backup_{_stamp(1767250300.0)}.json")
    assert len(list(tmp_path.glob("migration_backup_*.json"))) == 2


def test_migrate_backup_name_collision(tmp_path):
    migrate.migrate_legacy(tmp_path, make_legacy(), now=1767250000.0)
    (tmp_path / "rules.json").unlink()
    report = migrate.migrate_legacy(tmp_path, make_legacy(), now=1767250000.0)
    name = f"migration_backup_{_stamp(1767250000.0)}_2.json"
    assert report.backup.endswith(name)
    assert (tmp_path / name).exists()


def test_migrate_empty_legacy_writes_nothing(tmp_path):
    for bad in ({}, None):
        report = migrate.migrate_legacy(tmp_path, bad)
        assert report.migrated is False
        assert "旧配置为空" in report.reason
    assert list(tmp_path.iterdir()) == []
    assert migrate.load_migration_report(tmp_path) is None


def test_migrate_creates_data_dir(tmp_path):
    target = tmp_path / "nested" / "data"
    report = migrate.migrate_legacy(target, make_legacy(), now=1767250000.0)
    assert report.migrated is True
    assert (target / "rules.json").exists()

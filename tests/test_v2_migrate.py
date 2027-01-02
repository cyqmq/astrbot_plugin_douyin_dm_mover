"""2.0 转换层验收：旧规则 / 目标 / 模板 / 设置 → 2.0 数据 + 转换报告。

覆盖：目标资源去重合并、模板流式转换（含丢弃项 / 回退默认模板 / 幂等）、模板卡 → 模板引用、设置映射、
落盘只补缺失文件不覆盖、备份留证。
"""

from __future__ import annotations

import json
from datetime import datetime

from douyin_mover import migrate
from douyin_mover.core import templates as tpl_mod
from douyin_mover.core import validate
from douyin_mover.core.model import TargetRef


def make_legacy() -> dict:
    """一份贴近真实旧版的配置：旧模板、模板卡、多规则、被丢弃的设置。"""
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
                    {"id": "c5", "type": "button", "kind": "link", "label": "打开视频", "url": "{link}", "style": "primary", "x": 0, "y": 176},
                ],
            },
            {"id": "tpl_empty", "name": "空模板", "blocks": [], "msg_type": "auto"},
        ],
        "template_cards": [
            {"id": "tc1", "enabled": True, "templates": ["图文卡"]},
            {"id": "tc2", "enabled": False, "templates": ["图文卡"]},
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
                "template_card": {"enabled": True, "templates": ["图文卡"]},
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
        "sources": {"douyin": {"enabled": True, "types": {"emoji": True, "voice": False, "text": True}}},
        "gateway_mode": "subprocess",
        "douyin_cookies": "sessionid=secret",
        "device_id": "dev-1",
        "draft": "{...}",
        "draft_layout": "{}",
    }


def _tgt(value: str, kind: str = "group", adapter: str = "aiocqhttp") -> str:
    return migrate.target_resource_id(adapter, kind, value)


def _ref(value: str, template_id: str = "", kind: str = "group", adapter: str = "aiocqhttp") -> dict:
    return {"target_id": _tgt(value, kind, adapter), "template_id": template_id}


TPL_FLAT = migrate.template_id_for("tpl_flat", "图文卡")


# ============================================================
# 纯转换：规则与目标资源
# ============================================================


def test_convert_routes():
    legacy = make_legacy()
    warnings: list[str] = []
    _tpls, tpl_names = migrate.convert_templates(legacy, [], [], [])
    routes, targets, fallback_count = migrate.convert_routes(legacy, warnings, template_names=tpl_names)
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
    assert len(targets) == 8
    assert fallback_count == 1
    # 目标资源：按 平台 + 类型 + 编号 去重，id 确定
    assert [(t["adapter"], t["kind"], t["value"]) for t in targets] == [
        ("aiocqhttp", "group", "111"),
        ("aiocqhttp", "group", "222"),
        ("aiocqhttp", "group", "333"),
        ("aiocqhttp", "group", "444"),
        ("aiocqhttp", "group", "555"),
        ("aiocqhttp", "group", "666"),
        ("aiocqhttp", "group", "777"),
        ("aiocqhttp", "group", "999"),
    ]
    assert all(t["id"] == _tgt(t["value"]) and t["draft"] is False and t["enabled"] is True for t in targets)

    r1 = by_id["route_1"]
    assert r1["name"] == "视频卡片 → 福利群"
    assert r1["enabled"] is True
    assert r1["fallback"] is False
    assert r1["match"] == {
        "sources": [{"kind": "private", "id": "u1"}],
        "types": ["video_card"],
        "keywords_include": [],
        "keywords_exclude": [],
    }
    assert r1["targets"] == [_ref("111", TPL_FLAT), _ref("222", TPL_FLAT)]

    r2 = by_id["route_2"]
    assert r2["match"] == {
        "sources": [{"kind": "group", "id": "g1"}],
        "types": ["image"],
        "keywords_include": [],
        "keywords_exclude": [],
    }
    assert r2["targets"] == [_ref("333")]

    # 旧规则级 template_card → 模板引用；停用模板卡 / 缺卡 / 不存在的卡 → 用默认模板
    assert by_id["route_5"]["targets"] == [_ref("444", TPL_FLAT)]
    for rid, value in (("route_6", "555"), ("route_7", "666"), ("route_8", "777")):
        assert by_id[rid]["targets"] == [_ref(value)]

    fb = by_id["route_fallback"]
    assert fb["fallback"] is True
    assert fb["match"] == {"sources": [], "types": [], "keywords_include": [], "keywords_exclude": []}
    assert fb["targets"] == [_ref("999")]

    joined = "\n".join(warnings)
    assert "规则「没有目标」没有目标，已跳过" in joined
    assert "规则「坏目标」的目标「not-a-target」无法识别" in joined
    assert "消息类型「bogus」无法识别" in joined
    assert "senders_include 已按私聊好友来源转换" in joined
    assert "规则「缺模板」的目标「666」引用的模板卡不存在" in joined
    assert "规则「不存在的卡」的目标「777」引用的模板卡不存在" in joined
    # 转换结果必须通过 2.0 校验（目标资源存在、模板通过硬校验）
    assert (
        validate.validate_routes(
            routes,
            platform_ids={"aiocqhttp"},
            targets={t["id"]: t for t in targets},
            templates={t["id"]: t for t in _tpls},
        )
        == []
    )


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
    routes, targets, fallback_count = migrate.convert_routes(legacy, [])
    assert fallback_count == 0
    assert len(targets) == 2
    r = routes[0]
    assert r["enabled"] is False
    assert r["match"]["sources"] == [
        {"kind": "private", "id": "u1"},
        {"kind": "private", "id": "u2"},
        {"kind": "group", "id": "g1"},
        {"kind": "group", "id": "g2"},
    ]
    # 同一规则里重复写的同一目标只留一个
    assert r["targets"] == [_ref("1"), _ref("2", kind="private")]


def test_convert_routes_merges_same_target_across_routes_and_records_report():
    legacy = {
        "routes": [
            {"name": "甲", "targets": ["aiocqhttp:GroupMessage:1"], "match": {"types": ["text"]}},
            {"name": "乙", "targets": ["aiocqhttp:GroupMessage:1", "qq_official:group:2"], "match": {"types": ["image"]}},
        ]
    }
    result = migrate.convert_legacy(legacy)
    assert [t["value"] for t in result.targets] == ["1", "2"]
    assert result.targets[1]["adapter"] == "qq_official"
    # 两条规则引用同一个目标资源
    assert result.routes[0]["targets"][0]["target_id"] == result.routes[1]["targets"][0]["target_id"]
    assert any("重复" in m and "乙" in m for m in result.report.merged_targets)
    assert result.report.targets == 2


def test_convert_routes_invalid_default_target_and_empty():
    warnings: list[str] = []
    routes, targets, fb = migrate.convert_routes({"default_target_group": "bad"}, warnings)
    assert routes == [] and targets == [] and fb == 0
    assert any("默认目标群「bad」无法识别" in w for w in warnings)
    assert migrate.convert_routes({}, []) == ([], [], 0)
    assert migrate.convert_routes({"routes": "not-a-list"}, []) == ([], [], 0)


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
# 纯转换：模板
# ============================================================


def test_convert_templates_flat_blocks_to_flow_model():
    legacy = make_legacy()
    discarded: list[dict] = []
    warnings: list[str] = []
    fallback: list[str] = []
    templates, names = migrate.convert_templates(legacy, discarded, warnings, fallback)
    assert names == {"图文卡": TPL_FLAT}
    assert [t["name"] for t in templates] == ["图文卡"]  # auto 模板（自动生成）不迁移
    tpl = templates[0]
    assert tpl["id"] == TPL_FLAT and tpl["builtin"] is False
    assert [b["type"] for b in tpl["blocks"]] == ["text", "button"]
    # 旧占位符 {source} → ${source}，旧 peer_name → nickname，link → ${link}
    assert tpl["blocks"][0]["text"] == "${source} · ${nickname} · ${time}"
    assert tpl["blocks"][1]["label"] == "打开视频" and tpl["blocks"][1]["url"] == "${link}"
    assert all(b.get("id") for b in tpl["blocks"])
    # 固定坐标不迁移：记进 discarded（layout），积木本身保留
    assert any(d["type"] == "layout" and d["template"] == "图文卡" for d in discarded)
    # 空模板 → 回退默认模板并标注原因
    assert fallback == ["空模板"]
    assert any("空模板" in w and "回退默认模板" in w for w in warnings)
    assert any(d["type"] == "template" and d["template"] == "空模板" for d in discarded)
    # 转换后的模板能通过硬校验
    for t in templates:
        assert [i for i in tpl_mod.validate_template(t) if i["severity"] == "error"] == []


def test_convert_template_groups_same_row_buttons_and_drops_unknown_blocks():
    legacy = {
        "templates": [
            {
                "id": "t1",
                "name": "多按钮",
                "blocks": [
                    {"id": "a", "kind": "text", "label": "第一行", "x": 0, "y": 0},
                    {"id": "b", "kind": "text", "label": "同行文字", "x": 10, "y": 0},
                    {"id": "f", "kind": "gap", "value": 8, "x": 0, "y": 50},
                    {"id": "c", "kind": "button", "label": "甲", "url": "{link}", "x": 0, "y": 100},
                    {"id": "d", "kind": "button", "label": "乙", "url": "{link}", "x": 1, "y": 100},
                    {"id": "e", "kind": "unknown_kind", "x": 0, "y": 200},
                ],
            },
            {
                "id": "t2",
                "name": "视频在中间",
                "blocks": [
                    {"type": "text", "data": {"text": "开头"}},
                    {"type": "video", "data": {}},
                    {"type": "text", "data": {"text": "结尾"}},
                ],
            },
        ]
    }
    discarded: list[dict] = []
    warnings: list[str] = []
    fallback: list[str] = []
    templates, names = migrate.convert_templates(legacy, discarded, warnings, fallback)
    # 视频不在首尾 → 校验硬错误 → 回退默认模板
    assert names == {"多按钮": migrate.template_id_for("t1", "多按钮")}
    assert fallback == ["视频在中间"]
    assert any("视频积木只能放在第一位或最后一位" in w for w in warnings)
    tpl = templates[0]
    types = [b["type"] for b in tpl["blocks"]]
    assert types == ["row", "gap", "row"]
    assert [c["type"] for c in tpl["blocks"][0]["children"]] == ["text", "text"]
    assert [c["label"] for c in tpl["blocks"][2]["children"]] == ["甲", "乙"]
    assert all(c["url"] == "${link}" for c in tpl["blocks"][2]["children"])
    # 未知积木丢弃并写入报告
    assert any(d["type"] == "kind:unknown_kind" and d["block_id"] == "e" for d in discarded)


def test_convert_templates_is_idempotent_and_handles_garbage():
    legacy = make_legacy()
    a = migrate.convert_templates(legacy, [], [], [])
    b = migrate.convert_templates(legacy, [], [], [])
    assert a == b
    assert migrate.convert_templates({"templates": "nope"}, [], [], []) == ([], {})
    assert migrate.convert_templates({}, [], [], []) == ([], {})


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
        "retry_backoff_seconds": [1800, 1800, 1800, 1800],
        "recovery_enabled": True,
        "recovery_conversations": 30,
        "recovery_messages": 20,
        "max_message_length": 1500,
        "max_media_per_batch": 30,  # 旧 0 = 不分批
        "log_level": "WARNING",
        "alert_target": "aiocqhttp:GroupMessage:123456",
    }
    assert validate.validate_settings(settings) == []
    assert any("1800 秒" in w for w in warnings)
    assert any("不分批" in w for w in warnings)

    joined = "\n".join(dropped)
    assert "keyword_filters" in joined
    assert "senders_blacklist" in joined
    assert "card_enabled" in joined
    assert "sources.douyin.types" in joined and "表情开" in joined
    assert "gateway_mode" in joined
    # 模板已迁移：不再列为丢弃项
    assert not any(d.startswith("templates：") for d in dropped)

    # 工程配置不列在丢弃项里，只记键名
    assert "douyin_cookies" in ignored
    assert "device_id" in ignored
    assert "qq_adapter_id" not in ignored
    assert "routes" not in ignored
    assert "draft" not in ignored
    assert "templates" not in ignored
    assert "template_cards" not in ignored
    assert not any("secret" in line for line in dropped + ignored)


def test_convert_settings_header_template_dropped():
    legacy = {"header_template": "[自定义] {peer_name}"}
    _, dropped, ignored = migrate.convert_settings(legacy, [])
    assert any("header_template" in d and "自定义" in d and "模板" in d for d in dropped)
    assert "header_template" not in ignored


def test_convert_settings_no_templates_no_dropped_line():
    _, dropped, _ = migrate.convert_settings({"routes": []}, [])
    assert not any(d.startswith("templates：") for d in dropped)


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
    assert settings["retry_backoff_seconds"] == []  # 不自动重试：间隔清空
    assert settings["max_media_per_batch"] == 30
    assert "log_level" not in settings
    assert "alert_target" not in settings
    assert any("VERBOSE" in w for w in warnings)
    assert any("告警目标" in w for w in warnings)
    assert any("sources.douyin.types" in d and "文本关" in d for d in dropped)


def test_convert_legacy_report_counts():
    result = migrate.convert_legacy(make_legacy())
    r = result.report
    assert r.routes == 6
    assert r.fallback_routes == 1
    assert r.targets == 8
    assert r.templates == 1
    assert r.settings == 12
    assert r.migrated is False
    assert r.presets == ["group_card", "video_card", "text_alert"]
    assert len(r.fingerprint) == 64
    # 输出可直接 JSON 序列化
    json.dumps(result.routes, ensure_ascii=False)
    json.dumps(result.targets, ensure_ascii=False)
    json.dumps(result.templates, ensure_ascii=False)
    json.dumps(result.settings, ensure_ascii=False)
    report = r.to_dict()
    json.dumps(report, ensure_ascii=False)
    assert report["templates"] == 1 and report["discarded"]


def test_convert_legacy_is_deterministic_and_idempotent():
    legacy = make_legacy()
    a = migrate.convert_legacy(legacy)
    b = migrate.convert_legacy(legacy)
    assert a.routes == b.routes
    assert a.targets == b.targets
    assert a.templates == b.templates
    assert a.settings == b.settings
    assert a.report.to_dict() == b.report.to_dict()
    # 输入不被修改
    assert legacy == make_legacy()


def test_convert_legacy_handles_garbage():
    for bad in (None, [], "x", 123):
        result = migrate.convert_legacy(bad)
        assert result.routes == []
        assert result.targets == []
        assert result.templates == []
        assert result.settings == {}
    result = migrate.convert_legacy({"templates": "nope", "routes": {"a": 1}, "template_cards": 5})
    assert result.routes == []
    assert result.templates == []
    assert not any(d.startswith("templates：") for d in result.report.dropped)


def test_old_report_with_legacy_fields_still_loads():
    report = migrate.MigrationReport.from_dict({"routes": 2, "templates": 5, "dropped": ["x"], "discarded": [{"a": 1}]})
    assert report.routes == 2
    assert report.templates == 5
    assert report.dropped == ["x"]
    assert report.discarded == [{"a": 1}]
    assert migrate.MigrationReport.from_dict({"templates": "坏值"}).templates == 0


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
    assert report.files == ["targets.json", "templates.json", "rules.json", "settings.json"]
    name = f"migration_backup_{_stamp(1767250000.0)}.json"
    assert report.backup.endswith(name)
    assert (tmp_path / name).exists()

    rules_data = _read(tmp_path / "rules.json")
    assert rules_data["version"] == 1
    assert [r["id"] for r in rules_data["routes"]][-1] == "route_fallback"
    targets_data = _read(tmp_path / "targets.json")
    assert targets_data["version"] == 1 and len(targets_data["targets"]) == 8
    templates_data = _read(tmp_path / "templates.json")
    assert templates_data["version"] == 1 and [t["name"] for t in templates_data["templates"]] == ["图文卡"]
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
    assert saved_report.discarded == report.discarded
    # 转换后的数据能直接通过 2.0 校验
    assert (
        validate.validate_routes(
            rules_data["routes"],
            platform_ids={"aiocqhttp"},
            targets={t["id"]: t for t in targets_data["targets"]},
            templates={t["id"]: t for t in templates_data["templates"]},
        )
        == []
    )


def test_migrate_second_run_does_not_overwrite_or_duplicate(tmp_path):
    legacy = make_legacy()
    first = migrate.migrate_legacy(tmp_path, legacy, now=1767250000.0)
    names = ("rules.json", "targets.json", "templates.json", "settings.json")
    snapshot = {name: (tmp_path / name).read_text(encoding="utf-8") for name in names}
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
    settings_before = (tmp_path / "settings.json").read_text(encoding="utf-8")
    (tmp_path / "rules.json").unlink()
    report = migrate.migrate_legacy(tmp_path, legacy, now=1767250300.0)
    assert report.migrated is True
    assert report.files == ["rules.json"]
    assert (tmp_path / "settings.json").read_text(encoding="utf-8") == settings_before
    assert (tmp_path / "rules.json").exists()
    assert report.backup.endswith(f"migration_backup_{_stamp(1767250300.0)}.json")
    assert len(list(tmp_path.glob("migration_backup_*.json"))) == 2


def test_migrate_merges_into_existing_targets_and_templates(tmp_path):
    """已有目标 / 模板文件（用户在 2.0 里建过）时：只补缺的，规则改指向已有的那个。"""
    legacy = make_legacy()
    (tmp_path / "targets.json").write_text(
        json.dumps(
            {
                "version": 1,
                "targets": [
                    {"id": "tgt_user", "adapter": "aiocqhttp", "kind": "group", "value": "111", "display_name": "我的群"}
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (tmp_path / "templates.json").write_text(
        json.dumps(
            {
                "version": 1,
                "templates": [
                    {
                        "id": "tpl_user",
                        "name": "图文卡",
                        "blocks": [{"id": "b1", "type": "text", "text": "用户自己的"}],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    report = migrate.migrate_legacy(tmp_path, legacy, now=1767250000.0)
    assert report.migrated is True
    targets = _read(tmp_path / "targets.json")["targets"]
    assert [t["id"] for t in targets if t["value"] == "111"] == ["tgt_user"]
    assert len(targets) == 8  # 原有 1 个 + 新增 7 个
    templates = _read(tmp_path / "templates.json")["templates"]
    assert [t["id"] for t in templates] == ["tpl_user"]  # 同名旧模板不重复写
    routes = _read(tmp_path / "rules.json")["routes"]
    assert routes[0]["targets"][0] == {"target_id": "tgt_user", "template_id": "tpl_user"}
    assert report.files == ["targets.json", "rules.json", "settings.json"]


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
    for name in ("rules.json", "targets.json", "templates.json", "settings.json"):
        assert (target / name).exists()

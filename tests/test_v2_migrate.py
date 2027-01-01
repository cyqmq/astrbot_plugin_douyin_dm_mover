"""2.0 第 2 步验收：轻量转换层（旧规则 / 设置 → 2.0 数据 + 报告；旧模板与模板卡暂不转换、列丢弃项）。"""

from __future__ import annotations

import json
from datetime import datetime

from douyin_mover import migrate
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


# ============================================================
# 纯转换：规则
# ============================================================


def test_convert_routes():
    legacy = make_legacy()
    warnings: list[str] = []
    routes, target_count, fallback_count = migrate.convert_routes(legacy, warnings)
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
        {"adapter_id": "aiocqhttp", "kind": "group", "target_id": "111"},
        {"adapter_id": "aiocqhttp", "kind": "group", "target_id": "222"},
    ]

    r2 = by_id["route_2"]
    assert r2["match"] == {"sources": [{"kind": "group", "id": "g1"}], "types": ["image"]}
    assert r2["targets"] == [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "333"}]

    # 旧规则级 template_card / tgt_cards 不影响目标转换（模板暂不迁移）
    r5 = by_id["route_5"]
    assert r5["targets"] == [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "444"}]
    for rid, tid in (("route_6", "555"), ("route_7", "666"), ("route_8", "777")):
        assert by_id[rid]["targets"] == [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": tid}]

    fb = by_id["route_fallback"]
    assert fb["fallback"] is True
    assert fb["match"] == {"sources": [], "types": []}
    assert fb["targets"] == [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "999"}]

    joined = "\n".join(warnings)
    assert "规则「没有目标」没有目标，已跳过" in joined
    assert "规则「坏目标」的目标「not-a-target」无法识别" in joined
    assert "消息类型「bogus」无法识别" in joined
    assert "senders_include 已按私聊好友来源转换" in joined
    # 转换结果必须通过 2.0 校验
    assert validate.validate_routes(routes, platform_ids={"aiocqhttp"}) == []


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
    routes, target_count, fallback_count = migrate.convert_routes(legacy, [])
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
        {"adapter_id": "aiocqhttp", "kind": "group", "target_id": "1"},
        {"adapter_id": "aiocqhttp", "kind": "private", "target_id": "2"},
    ]


def test_convert_routes_invalid_default_target_and_empty():
    warnings: list[str] = []
    routes, count, fb = migrate.convert_routes({"default_target_group": "bad"}, warnings)
    assert routes == [] and count == 0 and fb == 0
    assert any("默认目标群「bad」无法识别" in w for w in warnings)
    assert migrate.convert_routes({}, []) == ([], 0, 0)
    assert migrate.convert_routes({"routes": "not-a-list"}, []) == ([], 0, 0)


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
    assert validate.validate_settings(settings) == []
    assert any("1800 秒" in w for w in warnings)
    assert any("不分批" in w for w in warnings)

    joined = "\n".join(dropped)
    assert "keyword_filters" in joined
    assert "senders_blacklist" in joined
    assert "card_enabled" in joined
    assert "sources.douyin.types" in joined and "表情开" in joined
    assert "gateway_mode" in joined
    # 旧模板 / 模板卡暂不转换：列为丢弃项，写清数量与名字
    assert "templates：旧模板「图文卡」、「空模板」、2 张模板卡未转换" in joined
    assert "暂不提供自定义模板" in joined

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
    assert any("header_template" in d and "自定义" in d and "内置格式" in d for d in dropped)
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
    assert r.routes == 6
    assert r.fallback_routes == 1
    assert r.targets == 8
    assert r.settings == 12
    assert r.migrated is False
    assert len(r.fingerprint) == 64
    # 输出可直接 JSON 序列化
    json.dumps(result.routes, ensure_ascii=False)
    json.dumps(result.settings, ensure_ascii=False)
    json.dumps(r.to_dict(), ensure_ascii=False)
    assert "templates" not in r.to_dict()


def test_convert_legacy_is_deterministic_and_idempotent():
    legacy = make_legacy()
    a = migrate.convert_legacy(legacy)
    b = migrate.convert_legacy(legacy)
    assert a.routes == b.routes
    assert a.settings == b.settings
    assert a.report.to_dict() == b.report.to_dict()
    # 输入不被修改
    assert legacy == make_legacy()


def test_convert_legacy_handles_garbage():
    for bad in (None, [], "x", 123):
        result = migrate.convert_legacy(bad)
        assert result.routes == []
        assert result.settings == {}
    result = migrate.convert_legacy({"templates": "nope", "routes": {"a": 1}, "template_cards": 5})
    assert result.routes == []
    assert not any(d.startswith("templates：") for d in result.report.dropped)


def test_old_report_with_templates_field_still_loads():
    report = migrate.MigrationReport.from_dict({"routes": 2, "templates": 5, "dropped": ["x"]})
    assert report.routes == 2
    assert report.dropped == ["x"]
    assert "templates" not in report.to_dict()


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
    assert report.files == ["rules.json", "settings.json"]
    name = f"migration_backup_{_stamp(1767250000.0)}.json"
    assert report.backup.endswith(name)
    assert (tmp_path / name).exists()
    assert not (tmp_path / "templates.json").exists()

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
    assert validate.validate_routes(rules_data["routes"], platform_ids={"aiocqhttp"}) == []


def test_migrate_second_run_does_not_overwrite_or_duplicate(tmp_path):
    legacy = make_legacy()
    first = migrate.migrate_legacy(tmp_path, legacy, now=1767250000.0)
    snapshot = {name: (tmp_path / name).read_text(encoding="utf-8") for name in ("rules.json", "settings.json")}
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
    assert (target / "settings.json").exists()

"""配置 schema / metadata / 版本单一来源的一致性回归。"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "_conf_schema.json"
METADATA_PATH = ROOT / "metadata.yaml"
REQUIREMENTS_PATH = ROOT / "requirements.txt"
MAIN_PATH = ROOT / "main.py"

NEW_KEYS: dict[str, dict] = {
    "sources": {
        "type": "object",
        "default": {
            "douyin": {
                "enabled": True,
                "types": {
                    "text": True,
                    "image": True,
                    "video_card": True,
                    "emoji": False,
                    "voice": False,
                    "other": True,
                },
            }
        },
    },
    "dedup_enabled": {"type": "bool", "default": True},
    "dedup_window_seconds": {"type": "int", "default": 300},
    "rate_limit_global_enabled": {"type": "bool", "default": True},
    "rate_limit_global_max_per_min": {"type": "int", "default": 30},
    "rate_limit_sender_enabled": {"type": "bool", "default": True},
    "rate_limit_sender_max_per_min": {"type": "int", "default": 10},
    "keyword_filters": {"type": "string", "default": ""},
    "require_peer": {"type": "bool", "default": False},
    "senders_blacklist": {"type": "string", "default": ""},
    "senders_whitelist": {"type": "string", "default": ""},
    "template_cards": {"type": "list", "default": []},
    "draft_layout": {"type": "string", "default": ""},
    "ua": {"type": "string", "default": ""},
    "frontier_recover_enabled": {"type": "bool", "default": True},
    "frontier_recover_conversations": {"type": "int", "default": 50},
    "frontier_recover_messages": {"type": "int", "default": 50},
    "frontier_http_timeout": {"type": "int", "default": 20},
    "frontier_cursor_persist": {"type": "bool", "default": True},
    "frontier_heartbeat_seconds": {"type": "int", "default": 15},
}

REQUIRED_KEYS = [
    *NEW_KEYS.keys(),
    "douyin_cookies",
    "self_uid",
    "gateway_mode",
    "qq_adapter_id",
    "default_target_group",
    "alert_target",
    "alert_only_once",
    "retry_enabled",
    "retry_interval_seconds",
    "retry_max_attempts",
    "card_enabled",
    "max_media_per_batch",
    "video_detail_enabled",
    "templates",
    "routes",
    "markdown_enabled",
    "sanitize_body",
    "include_link",
    "max_message_length",
    "header_template",
    "log_level",
    "login_timeout",
    "login_mfa_timeout",
    "mfa_mode",
    "login_backend",
    "auth_watchdog_minutes",
    "auth_failure_close_codes",
    "auth_failure_keywords",
]

SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)


def _load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _metadata_version() -> str:
    text = METADATA_PATH.read_text(encoding="utf-8")
    m = re.search(r"^version:\s*(.+?)\s*$", text, re.MULTILINE)
    assert m, "metadata.yaml 缺少 version 字段"
    return m.group(1).strip().strip("'\"")


def _metadata_pip_install() -> list[str]:
    lines = METADATA_PATH.read_text(encoding="utf-8").splitlines()
    in_block = False
    items: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not in_block:
            if re.match(r"^pip_install:\s*$", stripped):
                in_block = True
            continue
        if not stripped or stripped.startswith("#"):
            continue
        m = re.match(r"^-\s+(.+)$", stripped)
        if m:
            items.append(m.group(1).strip().strip("'\""))
            continue
        # 遇到下一个顶层字段即结束列表块
        break
    return items


def _normalize_req(req: str) -> str:
    return re.sub(r"\s+", "", req).lower()


def test_schema_is_valid_json_object() -> None:
    schema = _load_schema()
    assert isinstance(schema, dict)
    assert schema, "schema 不应为空"


def test_every_key_has_type_default_description() -> None:
    schema = _load_schema()
    for key, entry in schema.items():
        assert isinstance(entry, dict), f"{key} 应为对象"
        for field in ("type", "default", "description"):
            assert field in entry, f"{key} 缺少 {field}"
        assert isinstance(entry["type"], str) and entry["type"], f"{key}.type 应为非空字符串"
        assert isinstance(entry["description"], str) and entry["description"], (
            f"{key}.description 应为非空字符串"
        )


def test_object_entries_declare_items_recursively() -> None:
    """AstrBot 规范：type=object 必须带 items，且嵌套 object 同样需要。"""
    schema = _load_schema()

    def walk(node: dict, path: str) -> None:
        for key, entry in node.items():
            assert isinstance(entry, dict), f"{path}{key} 应为对象"
            if entry.get("type") == "object":
                items = entry.get("items")
                assert isinstance(items, dict) and items, (
                    f"{path}{key} 为 object 但缺少必需的 items 字段"
                )
                walk(items, f"{path}{key}.items.")
            elif "items" in entry:
                assert isinstance(entry["items"], dict), f"{path}{key}.items 应为对象"

    walk(schema, "")


def test_new_keys_present_with_expected_type_and_default() -> None:
    schema = _load_schema()
    for key, expected in NEW_KEYS.items():
        assert key in schema, f"schema 缺少新增键 {key}"
        assert schema[key]["type"] == expected["type"], f"{key}.type 不一致"
        assert schema[key]["default"] == expected["default"], f"{key}.default 不一致"
        assert isinstance(schema[key]["description"], str) and schema[key]["description"]


def test_required_code_keys_all_exist() -> None:
    schema = _load_schema()
    missing = [k for k in REQUIRED_KEYS if k not in schema]
    assert not missing, f"schema 缺少代码所需键: {missing}"


def test_metadata_version_is_semver_151() -> None:
    version = _metadata_version()
    assert SEMVER_RE.match(version), f"version 不是合法 semver: {version!r}"
    assert version == "1.55.0"


def test_main_no_hardcoded_old_version() -> None:
    source = MAIN_PATH.read_text(encoding="utf-8")
    assert "0.13.0" not in source, "main.py 仍硬编码旧版本 0.13.0"


def test_main_register_uses_plugin_version() -> None:
    source = MAIN_PATH.read_text(encoding="utf-8")
    m = re.search(r"@register\((.*?)\)", source, re.DOTALL)
    assert m, "main.py 找不到 @register(...) 装饰器"
    assert "_PLUGIN_VERSION" in m.group(1), "@register 块应使用 _PLUGIN_VERSION"


def test_requirements_match_metadata_pip_install() -> None:
    req_lines = [
        line.strip()
        for line in REQUIREMENTS_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    req_norm = {_normalize_req(line) for line in req_lines}
    meta_norm = {_normalize_req(item) for item in _metadata_pip_install()}
    assert meta_norm, "metadata.yaml pip_install 解析为空"
    assert req_norm == meta_norm, (
        f"requirements.txt 与 metadata.yaml pip_install 不一致: "
        f"仅 requirements={sorted(req_norm - meta_norm)}, "
        f"仅 metadata={sorted(meta_norm - req_norm)}"
    )

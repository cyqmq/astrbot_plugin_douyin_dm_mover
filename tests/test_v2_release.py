"""2.0 发布检查：版本号、插件配置、依赖、旧代码是否已删除。"""

from __future__ import annotations

import json
import os
import re

from douyin_mover.app import plugin as plugin_runtime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name: str) -> str:
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def test_metadata_version_is_2_0_0():
    text = _read("metadata.yaml")
    assert re.search(r"^version:\s*2\.0\.0\s*$", text, re.M)
    assert plugin_runtime.plugin_version(ROOT) == "2.0.0"


def test_main_registers_2_0_0():
    import main

    args = main.DouyinMoverPlugin.__dyf_register_args__
    assert args[3] == "2.0.0"


def test_schema_is_minimal_and_valid():
    schema = json.loads(_read("_conf_schema.json"))
    assert isinstance(schema, dict) and schema
    for key, item in schema.items():
        assert isinstance(item, dict), key
        assert item.get("type"), key
        assert "description" in item, key
        if item["type"] == "object":
            assert isinstance(item.get("items"), dict) and item["items"], f"{key} 是 object 必须带 items"
    # 2.0 的设置都在控制台里，插件配置页只剩一条提示；旧版配置项不再出现
    assert list(schema) == ["console_note"]
    for legacy_key in ("gateway_mode", "login_backend", "mfa_mode", "routes", "templates", "sources", "alert_target"):
        assert legacy_key not in schema


def test_requirements_only_what_2_0_uses():
    lines = [x.strip() for x in _read("requirements.txt").splitlines() if x.strip() and not x.startswith("#")]
    assert any(x.startswith("websocket-client") for x in lines)
    assert any(x.startswith("ecdsa") for x in lines)
    for gone in ("curl_cffi", "cryptography", "qrcode", "Pillow"):
        assert not any(x.lower().startswith(gone.lower()) for x in lines), gone
    meta = _read("metadata.yaml")
    for dep in lines:
        assert dep in meta, f"metadata.yaml 的 pip_install 缺少 {dep}"


def test_old_code_is_gone():
    for name in ("dyf_core", "dyf_gateway", "web", "dyf_config.py"):
        assert not os.path.exists(os.path.join(ROOT, name)), f"旧代码还在：{name}"
    assert not os.path.exists(os.path.join(ROOT, "tests", "test_dashboard.py"))
    assert not os.path.exists(os.path.join(ROOT, "tests", "test_frontier.py"))


def test_new_schema_does_not_trigger_migration_but_old_config_does():
    from douyin_mover.app.config import schema_defaults
    from douyin_mover.app.service import _legacy_changed

    defaults = schema_defaults(os.path.join(ROOT, "_conf_schema.json"))
    assert defaults == {"console_note": json.loads(_read("_conf_schema.json"))["console_note"]["default"]}
    # 全新安装：配置只有 console_note（默认值）→ 不算旧配置，不触发转换
    assert _legacy_changed({"console_note": defaults["console_note"]}, defaults) is False
    # 从 1.x 升级：配置里还留着旧键 → 触发转换
    assert _legacy_changed({"console_note": defaults["console_note"], "gateway_mode": "inprocess"}, defaults) is True
    assert _legacy_changed({"routes": [], "default_target_group": ""}, defaults) is True


def test_ui_never_uses_native_dialogs():
    """插件页面可能嵌在 AstrBot 控制台里，浏览器原生 confirm/alert/prompt 可能被拦掉，界面必须用页面内弹窗。"""
    ui_src = os.path.join(ROOT, "ui", "src")
    pat = re.compile(r"(?<![\w.$])(?:window\.)?(?:confirm|alert|prompt)\s*\(")
    hits = []
    for base, _dirs, files in os.walk(ui_src):
        for name in files:
            if not name.endswith((".vue", ".js")):
                continue
            path = os.path.join(base, name)
            with open(path, encoding="utf-8") as f:
                for lineno, line in enumerate(f, 1):
                    if pat.search(line):
                        hits.append(f"{os.path.relpath(path, ROOT)}:{lineno}: {line.strip()[:80]}")
    assert not hits, hits


def test_docs_mention_2_0_0():
    assert "## [2.0.0]" in _read("CHANGELOG.md")
    assert "2.0" in _read("README.md")
    assert "2.0" in _read("DESIGN.md")

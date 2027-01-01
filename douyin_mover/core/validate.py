"""规则与设置的校验（纯逻辑）：给保存接口用，返回中文问题列表，空列表 = 通过。

风格参考 mcp-schema-bridge 的「问题条目」：每条问题都带定位（第几条规则 / 规则名），
界面直接列出来给用户改，不用猜哪里错了。
"""

from __future__ import annotations

from typing import Any

from .model import MESSAGE_KINDS, SOURCE_KINDS, TARGET_KINDS, Route

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
_SETTING_KEYS = {
    "rate_limit_per_target_per_min",
    "rate_limit_global_per_min",
    "dedupe_window_seconds",
    "retry_max_attempts",
    "retry_backoff_seconds",
    "recovery_enabled",
    "recovery_conversations",
    "recovery_messages",
    "max_message_length",
    "max_media_per_batch",
    "log_level",
    "alert_target",
    "default_template_id",
}


def _route_dict(route: Any) -> dict:
    if isinstance(route, Route):
        return route.to_dict()
    return route if isinstance(route, dict) else {}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _check_target(
    target: Any,
    name: str,
    template_ids: set[str] | None,
    platform_ids: set[str] | None,
) -> list[str]:
    issues: list[str] = []
    if not isinstance(target, dict):
        return [f"规则「{name}」的目标格式不正确"]
    adapter_id = str(target.get("adapter_id") or "").strip()
    kind = str(target.get("kind") or "").strip()
    target_id = str(target.get("target_id") or "").strip()
    if not adapter_id:
        issues.append(f"规则「{name}」的目标缺少平台")
    elif platform_ids is not None and adapter_id not in platform_ids:
        issues.append(f"规则「{name}」的目标平台「{adapter_id}」不存在")
    if kind not in TARGET_KINDS:
        issues.append(f"规则「{name}」的目标类型不正确（只能是群聊或私聊）")
    if not target_id:
        issues.append(f"规则「{name}」的目标缺少会话编号")
    tpls = target.get("templates")
    if tpls is not None and not isinstance(tpls, list):
        issues.append(f"规则「{name}」的模板列表格式不正确")
    elif tpls and template_ids is not None:
        for tid in tpls:
            if str(tid) not in template_ids:
                issues.append(f"规则「{name}」引用了不存在的模板：{tid}")
    return issues


def validate_routes(
    routes: Any,
    template_ids: set[str] | None = None,
    platform_ids: set[str] | None = None,
) -> list[str]:
    """校验规则列表（Route 或原始 dict 均可）。

    template_ids / platform_ids 传 None 表示不检查该项（例如还没加载模板或平台列表）。
    """
    if not isinstance(routes, list):
        return ["规则列表格式不正确"]
    issues: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(routes, start=1):
        data = _route_dict(raw)
        rid = str(data.get("id") or "").strip()
        name = str(data.get("name") or "").strip() or f"第 {idx} 条"
        if not rid:
            issues.append(f"第 {idx} 条规则缺少 id")
        elif rid in seen_ids:
            issues.append(f"规则 id 重复：{rid}")
        if rid:
            seen_ids.add(rid)
        if not str(data.get("name") or "").strip():
            issues.append(f"第 {idx} 条规则缺少名称")

        match = data.get("match") if isinstance(data.get("match"), dict) else {}
        sources = match.get("sources") or []
        if not isinstance(sources, list):
            issues.append(f"规则「{name}」的来源列表格式不正确")
            sources = []
        for s in sources:
            if not isinstance(s, dict) or s.get("kind") not in SOURCE_KINDS or not str(s.get("id") or "").strip():
                issues.append(f"规则「{name}」的来源格式不正确")
        types = match.get("types") or []
        if not isinstance(types, list):
            issues.append(f"规则「{name}」的消息类型列表格式不正确")
            types = []
        for t in types:
            if t not in MESSAGE_KINDS:
                issues.append(f"规则「{name}」的消息类型不正确：{t}")

        targets = data.get("targets") or []
        if not isinstance(targets, list):
            issues.append(f"规则「{name}」的目标列表格式不正确")
            targets = []
        if not targets:
            issues.append(f"规则「{name}」没有目标")
        for t in targets:
            issues.extend(_check_target(t, name, template_ids, platform_ids))
    return issues


def _int_in_range(settings: dict, key: str, low: int, high: int | None, label: str) -> list[str]:
    value = settings[key]
    if not _is_int(value):
        return [f"{label}必须是整数"]
    if value < low or (high is not None and value > high):
        if high is None:
            return [f"{label}不能小于 {low}"]
        return [f"{label}必须在 {low}–{high} 之间"]
    return []


def validate_settings(settings: Any, template_ids: set[str] | None = None) -> list[str]:
    """校验设置（允许只传要改的键；未出现的键不检查）。"""
    if not isinstance(settings, dict):
        return ["设置格式不正确"]
    issues: list[str] = []
    for key in settings:
        if key not in _SETTING_KEYS:
            issues.append(f"未知设置项：{key}")

    if "rate_limit_per_target_per_min" in settings:
        issues += _int_in_range(settings, "rate_limit_per_target_per_min", 0, 600, "每个目标每分钟条数")
    if "rate_limit_global_per_min" in settings:
        issues += _int_in_range(settings, "rate_limit_global_per_min", 0, 6000, "全局每分钟条数")
    if "dedupe_window_seconds" in settings:
        value = settings["dedupe_window_seconds"]
        if not _is_number(value) or value < 0:
            issues.append("去重窗口必须是 0 或正数（秒）")
    if "retry_max_attempts" in settings:
        issues += _int_in_range(settings, "retry_max_attempts", 1, 10, "重试次数")
    if "retry_backoff_seconds" in settings:
        value = settings["retry_backoff_seconds"]
        if not isinstance(value, list) or not value:
            issues.append("重试间隔必须是非空列表（秒）")
        elif any(not _is_number(x) or x < 0 or x > 86400 for x in value):
            issues.append("重试间隔必须是 0–86400 秒之间的数字")
    if "recovery_enabled" in settings and not isinstance(settings["recovery_enabled"], bool):
        issues.append("断线补拉开关必须是开或关")
    if "recovery_conversations" in settings:
        issues += _int_in_range(settings, "recovery_conversations", 1, 500, "补拉检查的会话数")
    if "recovery_messages" in settings:
        issues += _int_in_range(settings, "recovery_messages", 1, 500, "每个会话补拉的条数")
    if "max_message_length" in settings:
        issues += _int_in_range(settings, "max_message_length", 1, 10000, "单条最大字数")
    if "max_media_per_batch" in settings:
        issues += _int_in_range(settings, "max_media_per_batch", 1, 30, "每批最多媒体数")
    if "log_level" in settings and settings["log_level"] not in LOG_LEVELS:
        issues.append("日志级别必须是 DEBUG / INFO / WARNING / ERROR")
    if "alert_target" in settings and not isinstance(settings["alert_target"], str):
        issues.append("告警会话必须是文本")
    if "default_template_id" in settings:
        tid = settings["default_template_id"]
        if not isinstance(tid, str) or not tid.strip():
            issues.append("默认模板不能为空")
        elif template_ids is not None and tid not in template_ids:
            issues.append(f"默认模板不存在：{tid}")
    return issues

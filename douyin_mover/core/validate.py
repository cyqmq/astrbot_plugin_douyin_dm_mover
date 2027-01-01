"""规则、目标与设置的校验（纯逻辑）：给保存接口用，返回中文问题列表，空列表 = 通过。

风格参考 mcp-schema-bridge 的「问题条目」：每条问题都带定位（第几条规则 / 规则名 / 目标名），
界面直接列出来给用户改，不用猜哪里错了。

规则里的目标引用「目标资源」（target_id + template_id）：
- 目标必须存在、不能是没填完的草稿目标；
- 模板必须存在；规则启用时引用的模板必须通过硬校验（见 core/templates.py）。
"""

from __future__ import annotations

from typing import Any

from .model import MESSAGE_KINDS, SOURCE_KINDS, TARGET_KINDS, Route, TargetResource
from .templates import split_issues, validate_template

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
}


def _route_dict(route: Any) -> dict:
    if isinstance(route, Route):
        return route.to_dict()
    return route if isinstance(route, dict) else {}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _target_dict(target: Any) -> dict:
    if isinstance(target, TargetResource):
        return target.to_dict()
    return target if isinstance(target, dict) else {}


def _target_label(data: dict) -> str:
    name = str(data.get("display_name") or "").strip()
    value = str(data.get("value") or "").strip()
    if name:
        return name
    if value:
        return value
    return str(data.get("id") or "未命名目标")


def _is_official(adapter: str, platform_types: dict[str, str] | None) -> bool:
    ptype = ""
    if platform_types and adapter in platform_types:
        ptype = str(platform_types.get(adapter) or "")
    if not ptype:
        ptype = adapter
    return ptype.lower().startswith("qq_official")


def validate_target(
    target: Any,
    *,
    platform_ids: set[str] | None = None,
    platform_types: dict[str, str] | None = None,
) -> list[str]:
    """校验一个 QQ 目标资源。"""
    if not isinstance(target, TargetResource | dict):
        return ["目标格式不正确"]
    data = _target_dict(target)
    label = _target_label(data)
    issues: list[str] = []
    adapter = str(data.get("adapter") or data.get("adapter_id") or "").strip()
    kind = str(data.get("kind") or "").strip()
    value = str(data.get("value") or "").strip()
    draft = bool(data.get("draft", False)) or not value
    if kind not in TARGET_KINDS:
        issues.append(f"目标「{label}」的类型不正确（只能是群聊或私聊）")
    elif kind == "private" and _is_official(adapter, platform_types):
        issues.append(f"目标「{label}」：QQ 官方机器人只能发到群聊，不能私聊")
    if draft:
        # 草稿目标：可以还没填完（缺平台 / 群号 / QQ 号），已填的部分仍然要合法
        if adapter and platform_ids is not None and adapter not in platform_ids:
            issues.append(f"目标「{label}」的平台「{adapter}」不存在")
        if value and not value.isdigit():
            issues.append(f"目标「{label}」的会话编号只能是数字")
    else:
        if not adapter:
            issues.append(f"目标「{label}」缺少平台")
        elif platform_ids is not None and adapter not in platform_ids:
            issues.append(f"目标「{label}」的平台「{adapter}」不存在")
        if not value.isdigit():
            issues.append(f"目标「{label}」的会话编号只能是数字")
    if len(str(data.get("display_name") or "")) > 80:
        issues.append(f"目标「{label}」的名称太长（最多 80 个字）")
    return issues


def validate_targets(
    targets: Any,
    *,
    platform_ids: set[str] | None = None,
    platform_types: dict[str, str] | None = None,
) -> list[str]:
    """校验目标列表（id 唯一 + 每个目标合法）。"""
    if not isinstance(targets, list):
        return ["目标列表格式不正确"]
    issues: list[str] = []
    seen: set[str] = set()
    for raw in targets:
        data = _target_dict(raw)
        tid = str(data.get("id") or "").strip()
        if not tid:
            issues.append("目标缺少 id")
        elif tid in seen:
            issues.append(f"目标 id 重复：{tid}")
        if tid:
            seen.add(tid)
        issues.extend(validate_target(data, platform_ids=platform_ids, platform_types=platform_types))
    return issues


def _check_target(
    target: Any,
    name: str,
    platform_ids: set[str] | None,
    *,
    targets: dict[str, TargetResource] | None = None,
    templates: dict[str, Any] | None = None,
    platform_types: dict[str, str] | None = None,
    mode: str = "enable",
) -> list[str]:
    issues: list[str] = []
    if not isinstance(target, dict):
        return [f"规则「{name}」的目标格式不正确"]
    if "target_id" in target and not target.get("adapter_id"):
        tid = str(target.get("target_id") or "").strip()
        template_id = str(target.get("template_id") or "").strip()
        if targets is not None:
            res = targets.get(tid)
            if res is None:
                issues.append(f"规则「{name}」引用的目标「{tid}」不存在")
            else:
                rdata = _target_dict(res)
                label = _target_label(rdata)
                if bool(rdata.get("draft", False)) or not str(rdata.get("value") or "").strip():
                    issues.append(f"规则「{name}」引用的目标「{label}」还没填完（草稿目标不能用在规则里）")
                if not bool(rdata.get("enabled", True)):
                    issues.append(f"规则「{name}」引用的目标「{label}」已停用")
        elif not tid:
            issues.append(f"规则「{name}」的目标缺少目标 id")
        if template_id and templates is not None:
            tpl = templates.get(template_id)
            if tpl is None:
                issues.append(f"规则「{name}」引用的模板「{template_id}」不存在")
            elif mode != "draft":
                adapter = ""
                res = targets.get(tid) if targets is not None else None
                if res is not None:
                    rdata = _target_dict(res)
                    adapter = str(rdata.get("adapter") or rdata.get("adapter_id") or "")
                ptype = ""
                if platform_types and adapter in platform_types:
                    ptype = str(platform_types.get(adapter) or "")
                errors, _ = split_issues(validate_template(tpl, platform_type=ptype, require_name=False))
                for err in errors:
                    where = f"（积木 {err.get('block_id') or err.get('path')}）" if err.get("block_id") else ""
                    issues.append(f"规则「{name}」的模板不能用：{err.get('message', '')}{where}")
        return issues

    # 旧式内嵌目标（没有目标资源时的兼容校验）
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
    return issues


def validate_routes(
    routes: Any,
    platform_ids: set[str] | None = None,
    *,
    targets: dict[str, TargetResource] | None = None,
    templates: dict[str, Any] | None = None,
    platform_types: dict[str, str] | None = None,
    mode: str = "enable",
) -> list[str]:
    """校验规则列表（Route 或原始 dict 均可）。

    platform_ids 传 None 表示不检查该项（例如还没加载平台列表）。
    targets / templates 传了表示规则目标是「目标资源引用」并检查引用是否存在。
    mode="draft" 允许停用的草稿规则引用有软/硬问题的模板（只提示，不拦保存）。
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

        rule_targets = data.get("targets") or []
        if not isinstance(rule_targets, list):
            issues.append(f"规则「{name}」的目标列表格式不正确")
            rule_targets = []
        if not rule_targets:
            issues.append(f"规则「{name}」没有目标")
        for t in rule_targets:
            issues.extend(
                _check_target(
                    t,
                    name,
                    platform_ids,
                    targets=targets,
                    templates=templates,
                    platform_types=platform_types,
                    mode=mode,
                )
            )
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


def validate_settings(settings: Any) -> list[str]:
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
        issues += _int_in_range(settings, "retry_max_attempts", 1, 10, "最多尝试次数（含首次）")
    if "retry_backoff_seconds" in settings:
        value = settings["retry_backoff_seconds"]
        attempts = settings.get("retry_max_attempts")
        only_retry_once = _is_int(attempts) and attempts == 1
        if not isinstance(value, list):
            issues.append("重试间隔必须是列表（秒）")
        elif not value and not only_retry_once:
            issues.append("重试间隔必须是非空列表（秒）")
        elif any(not _is_number(x) or x < 0 or x > 86400 for x in value):
            issues.append("重试间隔必须是 0–86400 秒之间的数字")
        elif _is_int(attempts) and attempts >= 1 and len(value) != attempts - 1:
            need = attempts - 1
            if need == 0:
                issues.append("最多尝试 1 次（含首次）表示不自动重试，重试间隔请留空")
            else:
                issues.append(f"重试间隔的个数要和尝试次数对应：最多尝试 {attempts} 次（含首次）需要 {need} 个间隔，现在有 {len(value)} 个")
    if "recovery_enabled" in settings and not isinstance(settings["recovery_enabled"], bool):
        issues.append("断线补拉开关必须是开或关")
    if "recovery_conversations" in settings:
        issues += _int_in_range(settings, "recovery_conversations", 1, 500, "补拉检查的会话数")
    if "recovery_messages" in settings:
        issues += _int_in_range(settings, "recovery_messages", 1, 500, "每个会话补拉的条数")
    if "max_message_length" in settings:
        issues += _int_in_range(settings, "max_message_length", 1, 3500, "每条 QQ 消息最多字数")
    if "max_media_per_batch" in settings:
        issues += _int_in_range(settings, "max_media_per_batch", 1, 30, "每批最多媒体数")
    if "log_level" in settings and settings["log_level"] not in LOG_LEVELS:
        issues.append("日志级别必须是 DEBUG / INFO / WARNING / ERROR")
    if "alert_target" in settings and not isinstance(settings["alert_target"], str):
        issues.append("告警会话必须是文本")
    return issues

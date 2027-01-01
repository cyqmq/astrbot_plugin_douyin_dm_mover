"""轻量转换层：旧版（1.x）配置 → 2.0 数据（规则 / 部分设置）+ 转换报告。

原则：
- 只做「能一一对应」的转换；对应不上的写进报告（丢弃项 / 忽略项），不猜、不静默丢。
- 幂等：同样输入永远得到同样输出（id 确定），重复执行不产生重复数据。
- 不覆盖：已有 2.0 数据文件不动，只补缺失的文件；每次真正写入前先把旧数据快照备份。
- 纯函数 convert_legacy(legacy) 负责转换（好测）；migrate_legacy(data_dir, legacy) 负责落盘。
- 旧模板 / 模板卡 2.0 暂不转换（自定义模板已整体移除，等界面阶段重新设计），在报告里列为丢弃项。

输出文件（数据目录）：
  rules.json       {"version": 1, "routes": [...]}
  settings.json    {"version": 1, "settings": {...}}   只含从旧配置迁移来的键（覆盖默认值）
  migration_report.json   最近一次转换报告（含旧数据指纹）
  migration_backup_<时间>.json   旧数据原始快照
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .core import defaults
from .core.model import Match, Route, SourceRef, TargetRef, new_id
from .core.validate import LOG_LEVELS

DATA_VERSION = defaults.DATA_VERSION

DEFAULT_HEADER_TEMPLATE = "[转发] {source} {peer_name} · {time}"
DEFAULT_QQ_ADAPTER = "aiocqhttp"

# 旧消息类型 → 2.0 消息类型（旧 MessageType 与 2.0 MESSAGE_KINDS 同名）
_TYPE_ALIASES = {
    "text": "text",
    "image": "image",
    "video_card": "video_card",
    "video": "video_card",
    "emoji": "emoji",
    "voice": "voice",
    "other": "other",
}

@dataclass
class MigrationReport:
    migrated: bool = False  # 本次是否真的写入了 2.0 数据文件
    reason: str = ""  # 迁移 / 未迁移的原因（普通中文）
    routes: int = 0
    targets: int = 0
    fallback_routes: int = 0
    settings: int = 0
    warnings: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)  # 没迁移的用户功能（中文说明）
    ignored_keys: list[str] = field(default_factory=list)  # 没迁移的工程配置键名
    files: list[str] = field(default_factory=list)  # 本次写出的文件名
    backup: str = ""  # 旧数据快照路径
    fingerprint: str = ""  # 旧数据指纹（判断旧数据是否变化）

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> MigrationReport:
        data = data if isinstance(data, dict) else {}
        out = cls()
        for key in (
            "migrated",
            "reason",
            "routes",
            "targets",
            "fallback_routes",
            "settings",
            "backup",
            "fingerprint",
        ):
            if key in data:
                setattr(out, key, data[key])
        for key in ("warnings", "dropped", "ignored_keys", "files"):
            value = data.get(key)
            if isinstance(value, list):
                setattr(out, key, [str(x) for x in value])
        return out


@dataclass
class ConversionResult:
    routes: list[dict] = field(default_factory=list)
    settings: dict = field(default_factory=dict)
    report: MigrationReport = field(default_factory=MigrationReport)


# ============================================================
# 小工具
# ============================================================


def fingerprint(legacy: Any) -> str:
    """旧数据指纹：键排序后的稳定 JSON 的 sha256。"""
    try:
        raw = json.dumps(legacy, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        raw = str(legacy)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _as_list(value: Any) -> list:
    if isinstance(value, list | tuple):
        return list(value)
    if isinstance(value, str):
        return [x for x in value.split(",")]
    return []


def _str_list(value: Any) -> list[str]:
    """列表或逗号分隔字符串 → 去空去重、保持顺序的字符串列表。"""
    out: list[str] = []
    for v in _as_list(value):
        if v is None:
            continue
        s = str(v).strip()
        if s and s not in out:
            out.append(s)
    return out


def _clamp_int(value: Any, low: int, high: int, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, n))


def parse_target(raw: Any, default_adapter: str = DEFAULT_QQ_ADAPTER) -> TargetRef | None:
    """旧目标写法 → TargetRef；无法识别返回 None。

    支持：
      aiocqhttp:GroupMessage:123      → 群聊 123
      aiocqhttp:FriendMessage:123     → 私聊 123
      qq:group:123                    → 群聊 123（用默认平台）
      123（纯数字）                    → 群聊 123（用默认平台）
    """
    t = str(raw or "").strip()
    adapter_default = str(default_adapter or "").strip() or DEFAULT_QQ_ADAPTER
    if not t:
        return None
    if t.startswith("qq:group:"):
        gid = t.split(":", 2)[2].strip()
        if gid.isdigit():
            return TargetRef(adapter_id=adapter_default, kind="group", target_id=gid)
        return None
    parts = t.split(":")
    if len(parts) == 3:
        adapter, mtype, cid = parts[0].strip(), parts[1].strip(), parts[2].strip()
        if not adapter or not cid:
            return None
        low = mtype.lower()
        if low.startswith("group"):
            kind = "group"
        elif low.startswith(("friend", "private", "c2c")):
            kind = "private"
        else:
            return None
        return TargetRef(adapter_id=adapter, kind=kind, target_id=cid)
    if len(parts) == 1 and t.isdigit():
        return TargetRef(adapter_id=adapter_default, kind="group", target_id=t)
    return None


def umo_of(target: TargetRef) -> str:
    """TargetRef → AstrBot 会话标识（告警目标用）。"""
    mtype = "GroupMessage" if target.kind == "group" else "FriendMessage"
    return f"{target.adapter_id}:{mtype}:{target.target_id}"


def _route_target_key(t: TargetRef) -> tuple[str, str, str]:
    return (t.adapter_id, t.kind, t.target_id)


# ============================================================
# 规则转换
# ============================================================


def _route_raw_targets(raw: dict) -> list[str]:
    targets = _str_list(raw.get("targets"))
    if targets:
        return targets
    single = str(raw.get("target") or "").strip()
    return [single] if single else []


def convert_routes(legacy: dict, warnings: list[str]) -> tuple[list[dict], int, int]:
    """旧 routes[] + default_target_group → (2.0 规则列表, 目标总数, 兜底规则数)。

    旧规则里的模板卡（tgt_cards / template_card）不转换：2.0 暂不提供自定义模板，
    转换报告会把用过的模板与模板卡列为丢弃项。
    """
    default_adapter = str(legacy.get("qq_adapter_id") or DEFAULT_QQ_ADAPTER).strip() or DEFAULT_QQ_ADAPTER

    routes: list[dict] = []
    used_ids: set[str] = set()
    target_count = 0
    raw_routes = legacy.get("routes") if isinstance(legacy.get("routes"), list) else []

    for idx, raw in enumerate(raw_routes, start=1):
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip() or f"规则 {idx}"
        raw_targets = _route_raw_targets(raw)
        if not raw_targets:
            warnings.append(f"规则「{name}」没有目标，已跳过")
            continue

        parsed: list[tuple[str, TargetRef]] = []
        seen_targets: set[tuple[str, str, str]] = set()
        for rt in raw_targets:
            ref = parse_target(rt, default_adapter)
            if ref is None:
                warnings.append(f"规则「{name}」的目标「{rt}」无法识别，已跳过")
                continue
            key = _route_target_key(ref)
            if key in seen_targets:
                continue
            seen_targets.add(key)
            parsed.append((rt, ref))
        if not parsed:
            warnings.append(f"规则「{name}」没有有效目标，已跳过")
            continue

        rid = str(raw.get("id") or "").strip() or f"route_{idx}"
        if rid in used_ids:
            base, n = rid, 2
            while rid in used_ids:
                rid = f"{base}_{n}"
                n += 1
        used_ids.add(rid)

        match = raw.get("match") if isinstance(raw.get("match"), dict) else {}
        types: list[str] = []
        for t in _as_list(match.get("types")):
            key = _TYPE_ALIASES.get(str(t).strip().lower())
            if key is None:
                warnings.append(f"规则「{name}」的消息类型「{t}」无法识别，已忽略")
                continue
            if key not in types:
                types.append(key)
        senders = _str_list(match.get("senders_include"))
        groups = _str_list(match.get("groups_include"))
        if senders:
            warnings.append(
                f"规则「{name}」的 senders_include 已按私聊好友来源转换（群聊里按发送者匹配 2.0 不支持）"
            )
        source_refs = [SourceRef(kind="private", id=s) for s in senders] + [
            SourceRef(kind="group", id=g) for g in groups
        ]

        targets = [
            TargetRef(adapter_id=ref.adapter_id, kind=ref.kind, target_id=ref.target_id)
            for _, ref in parsed
        ]
        target_count += len(targets)

        route = Route(
            id=rid,
            name=name,
            enabled=bool(raw.get("enabled", True)),
            fallback=False,
            match=Match(sources=source_refs, types=types),
            targets=targets,
        )
        routes.append(route.to_dict())

    fallback_count = 0
    default_raw = str(legacy.get("default_target_group") or "").strip()
    if default_raw:
        ref = parse_target(default_raw, default_adapter)
        if ref is None:
            warnings.append(f"默认目标群「{default_raw}」无法识别，已跳过")
        else:
            fid = "route_fallback"
            n = 2
            while fid in used_ids:
                fid = f"route_fallback_{n}"
                n += 1
            used_ids.add(fid)
            fb = Route(
                id=fid,
                name="默认目标（兜底）",
                enabled=True,
                fallback=True,
                match=Match(),
                targets=[TargetRef(adapter_id=ref.adapter_id, kind=ref.kind, target_id=ref.target_id)],
            )
            routes.append(fb.to_dict())
            target_count += 1
            fallback_count += 1

    return routes, target_count, fallback_count


# ============================================================
# 设置转换
# ============================================================

# (旧键, 判断「用户真的用过这个功能」, 报告里的中文说明)
_DROPPED_RULES: list[tuple[str, Any, str]] = [
    ("keyword_filters", lambda v: bool(str(v or "").strip()), "关键词过滤（2.0 不支持关键词过滤）"),
    ("senders_blacklist", lambda v: bool(str(v or "").strip()), "发送者黑名单"),
    ("senders_whitelist", lambda v: bool(str(v or "").strip()), "发送者白名单"),
    ("require_peer", lambda v: bool(v), "仅转发已解析对端的消息"),
    ("card_enabled", lambda v: bool(v), "信息卡片图渲染（2.0 不再生成卡片图）"),
    ("custom_sources", lambda v: bool(v), "旧来源卡（2.0 规则里直接写来源）"),
    ("custom_targets", lambda v: bool(v), "旧目标卡（2.0 规则里直接写目标）"),
    ("simple_targets", lambda v: bool(v), "旧目标卡（2.0 规则里直接写目标）"),
    ("advanced_target_cards", lambda v: bool(v), "高级目标卡开关"),
    ("float_log_enabled", lambda v: bool(v), "调试浮窗日志"),
    ("gateway_mode", lambda v: str(v or "").strip() == "subprocess", "网关模式：进程隔离（2.0 固定单进程）"),
    (
        "login_backend",
        lambda v: str(v or "").strip() not in ("", "alemonjs"),
        "登录后端选择（2.0 固定使用默认登录方式）",
    ),
    (
        "mfa_mode",
        lambda v: str(v or "").strip() not in ("", "auto_sms"),
        "二次验证方式选择（2.0 统一为扫码 + 短信验证码）",
    ),
    ("video_detail_enabled", lambda v: v is False, "关闭视频详情补全（2.0 始终补全标题与封面）"),
    ("include_link", lambda v: v is False, "关闭视频卡片附带链接（2.0 固定附带链接）"),
    ("markdown_enabled", lambda v: v is False, "关闭 Markdown 富文本（2.0 暂不提供 Markdown 排版）"),
    ("sanitize_body", lambda v: v is False, "关闭正文净化（2.0 固定净化正文）"),
    ("alert_only_once", lambda v: v is False, "关闭「同类告警只发一次」"),
]

# 被转换逻辑消费掉的旧键（不计入「忽略项」）
_CONSUMED_KEYS = {
    "templates",
    "routes",
    "template_cards",
    "default_target_group",
    "qq_adapter_id",
    "dedup_enabled",
    "dedup_window_seconds",
    "rate_limit_global_enabled",
    "rate_limit_global_max_per_min",
    "rate_limit_sender_enabled",
    "rate_limit_sender_max_per_min",
    "retry_enabled",
    "retry_max_attempts",
    "retry_interval_seconds",
    "frontier_recover_enabled",
    "frontier_recover_conversations",
    "frontier_recover_messages",
    "max_message_length",
    "max_media_per_batch",
    "log_level",
    "alert_target",
    "header_template",
    "sources",
    "template_version",
    "draft",
    "draft_layout",
}

_DEFAULT_TYPE_SWITCHES = {
    "text": True,
    "image": True,
    "video_card": True,
    "emoji": False,
    "voice": False,
    "other": True,
}
_TYPE_LABELS = {"text": "文本", "image": "图片", "video_card": "视频卡片", "emoji": "表情", "voice": "语音", "other": "其他"}


def convert_settings(
    legacy: dict, warnings: list[str]
) -> tuple[dict, list[str], list[str]]:
    """旧设置 → (只含迁移键的 2.0 设置覆盖项, 丢弃项中文说明, 忽略的工程配置键名)。"""
    out: dict[str, Any] = {}
    default_adapter = str(legacy.get("qq_adapter_id") or DEFAULT_QQ_ADAPTER).strip() or DEFAULT_QQ_ADAPTER

    # 去重
    if "dedup_enabled" in legacy or "dedup_window_seconds" in legacy:
        if "dedup_enabled" in legacy and not bool(legacy["dedup_enabled"]):
            out["dedupe_window_seconds"] = 0
        elif "dedup_window_seconds" in legacy:
            out["dedupe_window_seconds"] = _clamp_int(legacy["dedup_window_seconds"], 0, 365 * 86400, 300)

    # 限流
    if "rate_limit_global_enabled" in legacy or "rate_limit_global_max_per_min" in legacy:
        if "rate_limit_global_enabled" in legacy and not bool(legacy["rate_limit_global_enabled"]):
            out["rate_limit_global_per_min"] = 0
        elif "rate_limit_global_max_per_min" in legacy:
            out["rate_limit_global_per_min"] = _clamp_int(legacy["rate_limit_global_max_per_min"], 0, 6000, 30)
    if "rate_limit_sender_enabled" in legacy or "rate_limit_sender_max_per_min" in legacy:
        if "rate_limit_sender_enabled" in legacy and not bool(legacy["rate_limit_sender_enabled"]):
            out["rate_limit_per_target_per_min"] = 0
        elif "rate_limit_sender_max_per_min" in legacy:
            out["rate_limit_per_target_per_min"] = _clamp_int(
                legacy["rate_limit_sender_max_per_min"], 0, 600, 10
            )

    # 重试：旧的「固定间隔」→ 2.0 的重试间隔列表（只填一个值，每次重试都用它）
    if "retry_enabled" in legacy or "retry_max_attempts" in legacy or "retry_interval_seconds" in legacy:
        if "retry_enabled" in legacy and not bool(legacy["retry_enabled"]):
            out["retry_max_attempts"] = 1
        elif "retry_max_attempts" in legacy:
            out["retry_max_attempts"] = _clamp_int(legacy["retry_max_attempts"], 1, 10, 5)
        if "retry_interval_seconds" in legacy:
            interval = _clamp_int(legacy["retry_interval_seconds"], 0, 86400, 1800)
            out["retry_backoff_seconds"] = [interval]
            if interval >= 300:
                warnings.append(
                    f"旧的重试间隔是 {interval} 秒，已原样保留；2.0 默认是 5 秒 → 30 秒 → 2 分钟，可在设置里改。"
                )

    # 断线补拉
    if "frontier_recover_enabled" in legacy:
        out["recovery_enabled"] = bool(legacy["frontier_recover_enabled"])
    if "frontier_recover_conversations" in legacy:
        out["recovery_conversations"] = _clamp_int(legacy["frontier_recover_conversations"], 1, 500, 50)
    if "frontier_recover_messages" in legacy:
        out["recovery_messages"] = _clamp_int(legacy["frontier_recover_messages"], 1, 500, 50)

    # 内容
    if "max_message_length" in legacy:
        out["max_message_length"] = _clamp_int(legacy["max_message_length"], 1, 10000, 1000)
    if "max_media_per_batch" in legacy:
        n = _clamp_int(legacy["max_media_per_batch"], 0, 1000, 9)
        if n == 0:
            out["max_media_per_batch"] = 30
            warnings.append("旧的「图集不分批」已转换为每批最多 30 个媒体。")
        else:
            out["max_media_per_batch"] = _clamp_int(n, 1, 30, 9)

    # 运行
    if "log_level" in legacy:
        level = str(legacy["log_level"] or "").strip().upper()
        if level in LOG_LEVELS:
            out["log_level"] = level
        elif level:
            warnings.append(f"日志级别「{legacy['log_level']}」无法识别，已用默认 INFO。")
    if "alert_target" in legacy:
        raw_alert = str(legacy["alert_target"] or "").strip()
        if raw_alert:
            ref = parse_target(raw_alert, default_adapter)
            if ref is None:
                warnings.append(f"告警目标「{raw_alert}」无法识别，已留空。")
            else:
                out["alert_target"] = umo_of(ref)

    # 丢弃项（用户真的用过的已移除功能）
    dropped: list[str] = []
    for key, used, text in _DROPPED_RULES:
        if key in legacy and used(legacy[key]):
            dropped.append(f"{key}：{text}")

    header = str(legacy.get("header_template") or "").strip()
    if header and header != DEFAULT_HEADER_TEMPLATE:
        dropped.append(f"header_template：旧消息头模板「{header}」（2.0 暂不支持自定义消息头，使用内置格式）")

    # 模板：2.0 暂不提供自定义模板（积木那套已整体移除，等界面阶段重新设计）
    raw_tpls = legacy.get("templates") if isinstance(legacy.get("templates"), list) else []
    tpl_names = [
        str(t.get("name") or t.get("id") or f"模板 {i + 1}").strip()
        for i, t in enumerate(raw_tpls)
        if isinstance(t, dict) and not t.get("auto")
    ]
    raw_cards = legacy.get("template_cards") if isinstance(legacy.get("template_cards"), list) else []
    card_count = sum(1 for c in raw_cards if isinstance(c, dict))
    if tpl_names or card_count:
        parts: list[str] = []
        if tpl_names:
            parts.append("旧模板" + "、".join(f"「{n}」" for n in tpl_names))
        if card_count:
            parts.append(f"{card_count} 张模板卡")
        dropped.append("templates：" + "、".join(parts) + "未转换（2.0 暂不提供自定义模板，后续版本再处理）")

    sources_cfg = legacy.get("sources")
    if isinstance(sources_cfg, dict):
        douyin = sources_cfg.get("douyin") if isinstance(sources_cfg.get("douyin"), dict) else {}
        if douyin.get("enabled") is False:
            dropped.append("sources.douyin.enabled：关闭抖音来源（2.0 不接收时停用账号即可）")
        type_switches = douyin.get("types") if isinstance(douyin.get("types"), dict) else {}
        changed = [
            f"{_TYPE_LABELS.get(k, k)}{'开' if bool(type_switches[k]) else '关'}"
            for k, default_on in _DEFAULT_TYPE_SWITCHES.items()
            if k in type_switches and bool(type_switches[k]) != default_on
        ]
        if changed:
            dropped.append("sources.douyin.types：来源/类型总开关（" + "、".join(changed) + "；2.0 改在规则里选消息类型）")

    triggered = {item.split("：", 1)[0] for item in dropped if "：" in item}
    ignored = sorted(
        k
        for k in legacy
        if not str(k).startswith("_")
        and k not in _CONSUMED_KEYS
        and k not in triggered
        and k not in {rule[0] for rule in _DROPPED_RULES}
    )
    return out, dropped, ignored


# ============================================================
# 总入口：纯转换
# ============================================================


def convert_legacy(legacy: Any) -> ConversionResult:
    """纯函数：旧配置 dict → 2.0 数据 + 转换报告（不读写任何文件）。"""
    legacy = copy.deepcopy(legacy) if isinstance(legacy, dict) else {}
    report = MigrationReport(fingerprint=fingerprint(legacy))
    warnings: list[str] = []

    routes, target_count, fallback_count = convert_routes(legacy, warnings)
    settings, dropped, ignored = convert_settings(legacy, warnings)

    report.routes = max(0, len(routes) - fallback_count)
    report.targets = target_count
    report.fallback_routes = fallback_count
    report.settings = len(settings)
    report.warnings = warnings
    report.dropped = dropped
    report.ignored_keys = ignored
    return ConversionResult(routes=routes, settings=settings, report=report)


# ============================================================
# 落盘
# ============================================================


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _atomic_write(path: Path, data: Any) -> None:
    """先写临时文件再改名：写到一半断电也不会留下半个文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def migrate_legacy(data_dir: str | os.PathLike, legacy: Any, *, now: float | None = None) -> MigrationReport:
    """把旧配置转换成 2.0 数据文件（只补缺失文件，不覆盖已有数据），返回转换报告。

    - 旧配置为空：不写任何文件；
    - 已有全部 2.0 数据文件：不覆盖（旧数据有变化时在报告里说明）；
    - 部分文件缺失：只写缺失的文件，写之前备份旧数据快照。
    """
    data_path = Path(data_dir)
    data_path.mkdir(parents=True, exist_ok=True)
    legacy_dict = legacy if isinstance(legacy, dict) else {}
    result = convert_legacy(legacy_dict)
    report = result.report
    if not legacy_dict:
        report.migrated = False
        report.reason = "旧配置为空，无需转换"
        return report

    payloads: list[tuple[str, Any]] = [
        ("rules.json", {"version": DATA_VERSION, "routes": result.routes}),
        ("settings.json", {"version": DATA_VERSION, "settings": result.settings}),
    ]
    missing = [name for name, _ in payloads if not (data_path / name).exists()]
    if not missing:
        prev = _read_json(data_path / "migration_report.json")
        prev_fp = str(prev.get("fingerprint") or "") if isinstance(prev, dict) else ""
        report.migrated = False
        if prev_fp and prev_fp != report.fingerprint:
            report.reason = "2.0 数据已存在，未覆盖（旧数据与上次转换时不同；如需重新转换，请先备份并移除 rules.json / settings.json）"
        else:
            report.reason = "2.0 数据已存在，无需重复转换"
        if isinstance(prev, dict):
            report.backup = str(prev.get("backup") or "")
        return report

    stamp = datetime.fromtimestamp(now if now is not None else time.time()).strftime("%Y%m%d-%H%M%S")
    backup_path = data_path / f"migration_backup_{stamp}.json"
    n = 2
    while backup_path.exists():
        backup_path = data_path / f"migration_backup_{stamp}_{n}.json"
        n += 1
    _atomic_write(
        backup_path,
        {"ts": now if now is not None else time.time(), "fingerprint": report.fingerprint, "legacy": legacy_dict},
    )

    for name, payload in payloads:
        if name in missing:
            _atomic_write(data_path / name, payload)

    report.migrated = True
    report.reason = "已转换旧数据"
    report.files = missing
    report.backup = str(backup_path)
    _atomic_write(data_path / "migration_report.json", report.to_dict())
    return report


def load_migration_report(data_dir: str | os.PathLike) -> MigrationReport | None:
    """读取上次的转换报告（没有则返回 None）。"""
    data = _read_json(Path(data_dir) / "migration_report.json")
    return MigrationReport.from_dict(data) if isinstance(data, dict) else None


def new_route_id() -> str:
    """给界面新建规则用的 id 生成（与转换层共用前缀，避免撞车）。"""
    return new_id("route")


__all__ = [
    "DATA_VERSION",
    "ConversionResult",
    "MigrationReport",
    "convert_legacy",
    "convert_routes",
    "convert_settings",
    "fingerprint",
    "load_migration_report",
    "migrate_legacy",
    "new_route_id",
    "parse_target",
    "umo_of",
]

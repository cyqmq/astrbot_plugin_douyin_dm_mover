"""轻量转换层：旧版（1.x）配置 → 2.0 数据（规则 / 目标资源 / 模板 / 部分设置）+ 转换报告。

原则：
- 只做「能一一对应」的转换；对应不上的写进报告（丢弃项 / 忽略项），不猜、不静默丢。
- 幂等：同样输入永远得到同样输出（id 确定），重复执行不产生重复数据。
- 不覆盖：已有 2.0 数据文件不动，只补缺失的文件（规则引用的目标/模板缺失时补齐）；每次真正写入前先把旧数据快照备份。
- 纯函数 convert_legacy(legacy) 负责转换（好测）；migrate_legacy(data_dir, legacy) 负责落盘。

映射：
- 旧规则内嵌目标 → 独立目标资源（按 平台 + 类型 + 群号/QQ号 去重合并，合并项写进报告 merged_targets）；
  规则目标改为引用 {"target_id": "tgt_…", "template_id": "tpl_…"}。
- 旧模板（积木）→ 新流式模型（语义积木 + Row 行容器 + `${...}` 占位符）：
  固定坐标 / 固定行高不迁移（按原顺序流式排列，同一行的按钮 / 行内文字合并成 Row）；
  无法映射的积木写入报告 discarded；转换后校验不过的模板回退默认模板并标注原因。
- 旧 tgt_cards（模板卡）→ 规则目标 → 模板引用（每个目标只用一个模板，多张模板取第一张并提示）。
- 旧 auto 模板（由 header_template 自动生成）不迁移（不算用户模板）。

输出文件（数据目录）：
  rules.json       {"version": 1, "routes": [...]}
  targets.json     {"version": 1, "targets": [...]}
  templates.json   {"version": 1, "templates": [...]}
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
from .core.templates import PRESETS, convert_legacy_placeholders, validate_template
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
    templates: int = 0
    fallback_routes: int = 0
    settings: int = 0
    warnings: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)  # 没迁移的用户功能（中文说明）
    discarded: list[dict] = field(default_factory=list)  # 旧模板里没迁移的积木（模板 / 积木 / 原因）
    merged_targets: list[str] = field(default_factory=list)  # 合并的重复目标
    fallback_templates: list[str] = field(default_factory=list)  # 转换失败、回退默认模板的旧模板
    presets: list[str] = field(default_factory=list)  # 可用的预设模板（转不了旧模板时从这里开始）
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
        if "migrated" in data:
            out.migrated = bool(data["migrated"])
        for key in ("reason", "backup", "fingerprint"):
            if key in data:
                setattr(out, key, str(data[key] or ""))
        for key in ("routes", "targets", "templates", "fallback_routes", "settings"):
            if key in data:
                try:
                    setattr(out, key, max(0, int(data[key] or 0)))
                except (TypeError, ValueError):
                    setattr(out, key, 0)
        for key in ("warnings", "dropped", "ignored_keys", "files", "merged_targets", "fallback_templates", "presets"):
            value = data.get(key)
            if isinstance(value, list):
                setattr(out, key, [str(x) for x in value])
        discarded = data.get("discarded")
        if isinstance(discarded, list):
            out.discarded = [dict(x) for x in discarded if isinstance(x, dict)]
        return out


@dataclass
class ConversionResult:
    routes: list[dict] = field(default_factory=list)
    targets: list[dict] = field(default_factory=list)
    templates: list[dict] = field(default_factory=list)
    settings: dict = field(default_factory=dict)
    template_names: dict[str, str] = field(default_factory=dict)  # 旧模板名 → 新模板 id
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


def _short_hash(text: str, n: int = 10) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:n]


def target_resource_id(adapter: str, kind: str, value: str) -> str:
    """目标资源的确定性 id（同样的 平台 + 类型 + 群号/QQ号 永远得到同一个 id，保证转换幂等）。"""
    return "tgt_" + _short_hash(f"{adapter}:{kind}:{value}")


def template_id_for(raw_id: str, name: str) -> str:
    """旧模板 → 新模板的确定性 id。"""
    return "tpl_" + _short_hash(f"{raw_id}|{name}")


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
# 模板转换（旧积木 → 新流式模型）
# ============================================================


def _flat_order_key(block: dict, index: int) -> tuple[int, int, int]:
    try:
        y = int(block.get("y") or 0)
    except (TypeError, ValueError):
        y = 0
    try:
        x = int(block.get("x") or 0)
    except (TypeError, ValueError):
        x = 0
    return (y, x, index)


def _is_flat_block(b: dict) -> bool:
    """旧「扁平积木」：没有 data 字段，用 kind 表示类型（label/url/style/value + x/y）。"""
    return b.get("kind") is not None and not isinstance(b.get("data"), dict)


def _legacy_button_style(value: Any) -> str:
    style = str(value or "primary")
    return style if style in ("primary", "default", "success", "danger") else "primary"


def _convert_one_block(
    b: dict,
    template_name: str,
    template_id: str,
    discarded: list[dict],
) -> list[dict]:
    """单个旧积木 → 新积木列表（可能 0 个、1 个或多个：例如旧 heading → 标题 + 描述）。"""
    bid = str(b.get("id") or "")
    data = b.get("data") if isinstance(b.get("data"), dict) else None

    def drop(kind_text: str, reason: str) -> list[dict]:
        discarded.append(
            {"template": template_name, "template_id": template_id, "block_id": bid, "type": kind_text, "reason": reason}
        )
        return []

    def text_of(key: str, default: str = "") -> str:
        return convert_legacy_placeholders(b.get(key) if b.get(key) is not None else default)

    if _is_flat_block(b):
        kind = str(b.get("kind") or "").strip()
        if kind == "text":
            return [{"type": "text", "text": text_of("label")}]
        if kind == "title":
            return [{"type": "title", "text": text_of("label") or "${title}"}]
        if kind == "desc":
            return [{"type": "desc", "text": text_of("label") or "${desc}"}]
        if kind in ("image", "image_url", "gif"):
            url = text_of("url")
            if kind == "image" and not url:
                return [{"type": "image", "source": "media", "url": ""}]
            return [{"type": "image", "source": "url", "url": url or "${image}"}]
        if kind in ("video", "video_url"):
            url = text_of("url")
            if kind == "video" and not url:
                return [{"type": "video", "source": "media", "url": ""}]
            return [{"type": "video", "source": "url", "url": url or "${video}"}]
        if kind in ("button", "link"):
            return [
                {
                    "type": "button",
                    "label": text_of("label") or "打开链接",
                    "url": text_of("url") or "${link}",
                    "style": _legacy_button_style(b.get("style")),
                }
            ]
        if kind == "divider":
            return [{"type": "divider"}]
        if kind == "gap":
            size = _clamp_int(b.get("value"), 0, 64, 12)
            return [{"type": "gap", "size": size}]
        if kind == "heading":
            return [{"type": "title", "text": text_of("label") or "${title}"}]
        return drop(f"kind:{kind or '空'}", "无法识别的积木类型")

    # 主线「data」积木
    if data is None:
        data = {}
    btype = str(b.get("type") or "").strip()

    def d(key: str, default: str = "") -> str:
        return convert_legacy_placeholders(data.get(key) if data.get(key) is not None else default)

    if btype == "text":
        return [{"type": "text", "text": d("text")}]
    if btype == "heading":
        return [
            {"type": "title", "text": d("title") or "${title}"},
            {"type": "desc", "text": d("body") or "${desc}"},
        ]
    if btype == "media":
        image = d("image")
        out: list[dict] = []
        if image:
            out.append({"type": "image", "source": "url", "url": image})
        else:
            out.append({"type": "image", "source": "media", "url": ""})
        if data.get("title"):
            out.append({"type": "title", "text": d("title")})
        if data.get("desc"):
            out.append({"type": "desc", "text": d("desc")})
        return out
    if btype == "image":
        return [{"type": "image", "source": "media", "url": ""}]
    if btype == "video":
        return [{"type": "video", "source": "media", "url": ""}]
    if btype == "image_url":
        return [{"type": "image", "source": "url", "url": "${image}"}]
    if btype == "video_url":
        return [{"type": "video", "source": "url", "url": "${video}"}]
    if btype == "source":
        return [{"type": "source"}]
    if btype == "peer_name":
        return [{"type": "nickname"}]
    if btype == "time":
        return [{"type": "time"}]
    if btype == "title":
        return [{"type": "title", "text": "${title}"}]
    if btype == "desc":
        return [{"type": "desc", "text": "${desc}"}]
    if btype == "link":
        label = d("label")
        url = d("url")
        if label or url:
            return [{"type": "button", "label": label or "打开链接", "url": url or "${link}", "style": "primary"}]
        return [{"type": "link", "text": "${link}"}]
    if btype == "button":
        return [
            {
                "type": "button",
                "label": d("text") or d("label") or "打开链接",
                "url": d("url") or "${link}",
                "style": _legacy_button_style(data.get("style")),
            }
        ]
    if btype == "divider":
        return [{"type": "divider"}]
    if btype == "gap":
        size = _clamp_int(data.get("value") or data.get("size"), 0, 64, 12)
        return [{"type": "gap", "size": size}]
    return drop(f"type:{btype or '空'}", "无法识别的积木类型")


def _flat_row_category(b: dict) -> str:
    """旧扁平积木里能同行合并的两类：按钮（button/link）与行内文字（text/desc）。"""
    if not _is_flat_block(b):
        return ""
    kind = str(b.get("kind") or "")
    if kind in ("button", "link"):
        return "button"
    if kind in ("text", "desc"):
        return "text"
    return ""


def _group_legacy_blocks(blocks: list[dict]) -> list[list[dict]]:
    """把旧积木整理成「行」：扁平积木按 (y, x) 排序；同一 y 的连续按钮 / 连续行内文字归为同一行。"""
    if not any(_is_flat_block(b) for b in blocks):
        return [[b] for b in blocks if isinstance(b, dict)]
    ordered = [b for _, b in sorted(enumerate(blocks), key=lambda ib: _flat_order_key(ib[1], ib[0]))]
    rows: list[list[dict]] = []
    for b in ordered:
        if not isinstance(b, dict):
            continue
        cat = _flat_row_category(b)
        if rows and cat and _flat_row_category(rows[-1][0]) == cat:
            prev_y = rows[-1][-1].get("y")
            cur_y = b.get("y")
            try:
                same_row = prev_y is not None and cur_y is not None and int(prev_y) == int(cur_y)
            except (TypeError, ValueError):
                same_row = False
            if same_row:
                rows[-1].append(b)
                continue
        rows.append([b])
    return rows


def convert_template(
    raw: dict,
    discarded: list[dict],
    warnings: list[str],
) -> tuple[dict | None, str]:
    """把一个旧模板转成新模板；返回 (新模板 dict 或 None, 失败原因)。"""
    name = str(raw.get("name") or raw.get("id") or "").strip() or "未命名模板"
    raw_id = str(raw.get("id") or "").strip()
    tid = template_id_for(raw_id, name)
    raw_blocks = raw.get("blocks")
    blocks: list[dict] = []

    if isinstance(raw_blocks, list) and raw_blocks:
        has_flat = any(isinstance(b, dict) and _is_flat_block(b) for b in raw_blocks)
        if has_flat:
            # 固定坐标 / 固定行高不迁移：只保留顺序与同行分组
            discarded.append(
                {
                    "template": name,
                    "template_id": tid,
                    "block_id": "",
                    "type": "layout",
                    "reason": "固定坐标 / 固定行高不迁移（已按原顺序改为流式排列）",
                }
            )
        rows = _group_legacy_blocks([b for b in raw_blocks if isinstance(b, dict)])
        counter = 0
        for row in rows:
            converted_rows = [_convert_one_block(b, name, tid, discarded) for b in row]
            flat_blocks = [item for sub in converted_rows for item in sub]
            if not flat_blocks:
                continue
            if len(flat_blocks) == 1:
                counter += 1
                block = dict(flat_blocks[0])
                block["id"] = f"b_{counter}"
                blocks.append(block)
            else:
                counter += 1
                children = []
                for item in flat_blocks:
                    counter += 1
                    child = dict(item)
                    child["id"] = f"b_{counter}"
                    children.append(child)
                blocks.append({"id": f"b_{counter - len(flat_blocks)}", "type": "row", "children": children})
    elif isinstance(raw.get("content"), str) and raw["content"].strip():
        blocks = [{"id": "b_1", "type": "text", "text": convert_legacy_placeholders(raw["content"])}]

    if not blocks:
        return None, "旧模板是空的（没有可转换的积木）"

    tpl = {"id": tid, "name": name, "blocks": blocks, "builtin": False, "preset": ""}
    errors = [i for i in validate_template(tpl) if i.get("severity") == "error"]
    if errors:
        first = errors[0].get("message") or "校验没通过"
        return None, f"转换后校验没通过（{first}）"
    return tpl, ""


def convert_templates(
    legacy: dict,
    discarded: list[dict],
    warnings: list[str],
    fallback_templates: list[str],
) -> tuple[list[dict], dict[str, str]]:
    """旧 templates[] → (新模板列表, 旧模板名 → 新模板 id)。auto 模板（自动生成）不迁移。"""
    raw_templates = legacy.get("templates") if isinstance(legacy.get("templates"), list) else []
    out: list[dict] = []
    name_map: dict[str, str] = {}
    seen_ids: set[str] = set()
    for raw in raw_templates:
        if not isinstance(raw, dict):
            continue
        if raw.get("auto"):
            continue
        name = str(raw.get("name") or raw.get("id") or "").strip() or "未命名模板"
        tpl, reason = convert_template(raw, discarded, warnings)
        if tpl is None:
            if reason:
                fallback_templates.append(name)
                warnings.append(f"旧模板「{name}」{reason}，已回退默认模板")
                discarded.append(
                    {"template": name, "template_id": "", "block_id": "", "type": "template", "reason": reason}
                )
            continue
        if tpl["id"] in seen_ids:
            continue
        seen_ids.add(tpl["id"])
        out.append(tpl)
        name_map[name] = tpl["id"]
    return out, name_map


# ============================================================
# 规则与目标资源转换
# ============================================================


def _route_raw_targets(raw: dict) -> list[str]:
    targets = _str_list(raw.get("targets"))
    if targets:
        return targets
    single = str(raw.get("target") or "").strip()
    return [single] if single else []


def _target_resource(ref: TargetRef) -> dict:
    return {
        "id": target_resource_id(ref.adapter_id, ref.kind, ref.target_id),
        "adapter": ref.adapter_id,
        "kind": ref.kind,
        "value": ref.target_id,
        "display_name": "",
        "remark": "",
        "enabled": True,
        "draft": False,
        "default_template_id": "",
        "last_test_at": 0.0,
        "last_test_ok": None,
    }


def _card_template_id(
    route_raw: dict,
    raw_target: str,
    ref: TargetRef,
    cards: dict[str, dict],
    template_names: dict[str, str],
    fallback_templates: list[str],
    warnings: list[str],
    route_name: str,
) -> str:
    """旧模板卡（tgt_cards / template_card）→ 规则目标用的模板 id；没有返回空串（用默认模板）。"""
    tgt_cards = route_raw.get("tgt_cards") if isinstance(route_raw.get("tgt_cards"), dict) else {}
    card_id = tgt_cards.get(raw_target) or tgt_cards.get(umo_of(ref))
    names: list[str] = []
    enabled = True
    if card_id:
        entity = cards.get(str(card_id))
        if not isinstance(entity, dict):
            warnings.append(f"规则「{route_name}」的目标「{raw_target}」引用的模板卡不存在，已用默认模板")
            return ""
        enabled = bool(entity.get("enabled", True))
        names = [str(x) for x in (entity.get("templates") or []) if str(x).strip()]
    else:
        card = route_raw.get("template_card")
        if isinstance(card, dict) and card.get("templates"):
            enabled = bool(card.get("enabled", True))
            names = [str(x) for x in (card.get("templates") or []) if str(x).strip()]
    if not names:
        return ""
    if not enabled:
        return ""
    if len(names) > 1:
        warnings.append(
            f"规则「{route_name}」的目标「{raw_target}」的模板卡里有 {len(names)} 张模板，"
            f"2.0 每个目标只用一个模板，已取第一张「{names[0]}」"
        )
    for name in names:
        tid = template_names.get(name)
        if tid:
            return tid
        if name in fallback_templates:
            warnings.append(f"规则「{route_name}」用的旧模板「{name}」转换失败，已回退默认模板")
            return ""
        warnings.append(f"规则「{route_name}」用的模板「{name}」不存在，已用默认模板")
        return ""
    return ""


def convert_routes(
    legacy: dict,
    warnings: list[str],
    *,
    template_names: dict[str, str] | None = None,
    fallback_templates: list[str] | None = None,
    merged: list[str] | None = None,
) -> tuple[list[dict], list[dict], int]:
    """旧 routes[] + default_target_group → (2.0 规则列表, 目标资源列表, 兜底规则数)。

    - 目标按 平台 + 类型 + 群号/QQ号 去重成独立目标资源；重复项记进 merged；
    - 规则目标写成 {"target_id": …, "template_id": …}；旧模板卡（tgt_cards / template_card）映射到 template_id。
    """
    default_adapter = str(legacy.get("qq_adapter_id") or DEFAULT_QQ_ADAPTER).strip() or DEFAULT_QQ_ADAPTER
    template_names = dict(template_names or {})
    fallback_templates = list(fallback_templates or [])
    merged = merged if merged is not None else []
    cards: dict[str, dict] = {}
    raw_cards = legacy.get("template_cards") if isinstance(legacy.get("template_cards"), list) else []
    for c in raw_cards:
        if isinstance(c, dict) and str(c.get("id") or "").strip():
            cards[str(c["id"]).strip()] = c

    resources: dict[tuple[str, str, str], dict] = {}
    order: list[tuple[str, str, str]] = []

    def add_target(ref: TargetRef, where: str) -> str:
        key = _route_target_key(ref)
        if key not in resources:
            resources[key] = _target_resource(ref)
            order.append(key)
        else:
            merged.append(f"{ref.adapter_id}:{ref.kind}:{ref.target_id}（{where} 与前面的目标重复，已合并）")
        return resources[key]["id"]

    routes: list[dict] = []
    used_ids: set[str] = set()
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

        route_targets: list[dict] = []
        for rt, ref in parsed:
            tgt_id = add_target(ref, f"规则「{name}」")
            template_id = _card_template_id(
                raw, rt, ref, cards, template_names, fallback_templates, warnings, name
            )
            route_targets.append({"target_id": tgt_id, "template_id": template_id})

        route = Route(
            id=rid,
            name=name,
            enabled=bool(raw.get("enabled", True)),
            fallback=False,
            match=Match(sources=source_refs, types=types),
        )
        data = route.to_dict()
        data["targets"] = route_targets
        routes.append(data)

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
            fb = Route(id=fid, name="默认目标（兜底）", enabled=True, fallback=True, match=Match())
            data = fb.to_dict()
            data["targets"] = [{"target_id": add_target(ref, "默认目标群"), "template_id": ""}]
            routes.append(data)
            fallback_count += 1

    return routes, [resources[k] for k in order], fallback_count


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
    ("custom_targets", lambda v: bool(v), "旧目标卡配置（2.0 目标改成独立的目标资源，规则里的目标已自动转换）"),
    ("simple_targets", lambda v: bool(v), "旧目标卡配置（2.0 目标改成独立的目标资源）"),
    ("advanced_target_cards", lambda v: bool(v), "旧目标卡高级开关（2.0 目标改成独立的目标资源）"),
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
    ("markdown_enabled", lambda v: v is False, "关闭 Markdown 富文本（2.0 用模板排版，不再用 Markdown）"),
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
        out["max_message_length"] = _clamp_int(legacy["max_message_length"], 1, 3500, 1000)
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

    # 重试间隔个数要和「最多尝试次数（含首次）」对应：旧的单一间隔按次数补齐
    if "retry_max_attempts" in out or "retry_backoff_seconds" in out:
        base = defaults.default_settings()
        base.update(out)
        norm = defaults.normalize_settings(base)
        out["retry_max_attempts"] = norm["retry_max_attempts"]
        out["retry_backoff_seconds"] = norm["retry_backoff_seconds"]

    # 丢弃项（用户真的用过的已移除功能）
    dropped: list[str] = []
    for key, used, text in _DROPPED_RULES:
        if key in legacy and used(legacy[key]):
            dropped.append(f"{key}：{text}")

    header = str(legacy.get("header_template") or "").strip()
    if header and header != DEFAULT_HEADER_TEMPLATE:
        dropped.append(
            f"header_template：旧消息头模板「{header}」（2.0 用模板排版，可在模板里加文字积木自定义消息头）"
        )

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
    discarded: list[dict] = []
    merged: list[str] = []
    fallback_templates: list[str] = []

    templates, template_names = convert_templates(legacy, discarded, warnings, fallback_templates)
    routes, targets, fallback_count = convert_routes(
        legacy,
        warnings,
        template_names=template_names,
        fallback_templates=fallback_templates,
        merged=merged,
    )
    settings, dropped, ignored = convert_settings(legacy, warnings)

    report.routes = max(0, len(routes) - fallback_count)
    report.targets = len(targets)
    report.templates = len(templates)
    report.fallback_routes = fallback_count
    report.settings = len(settings)
    report.warnings = warnings
    report.dropped = dropped
    report.discarded = discarded
    report.merged_targets = merged
    report.fallback_templates = fallback_templates
    report.presets = [p["id"] for p in PRESETS]
    report.ignored_keys = ignored
    return ConversionResult(
        routes=routes,
        targets=targets,
        templates=templates,
        settings=settings,
        template_names=template_names,
        report=report,
    )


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


def _existing_list(path: Path, key: str) -> list[dict] | None:
    """读已有数据文件里的列表；文件不存在返回 None，损坏按空列表处理。"""
    if not path.exists():
        return None
    data = _read_json(path)
    raw = data.get(key) if isinstance(data, dict) else data
    return [dict(x) for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []


def migrate_legacy(data_dir: str | os.PathLike, legacy: Any, *, now: float | None = None) -> MigrationReport:
    """把旧配置转换成 2.0 数据文件（只补缺失文件，不覆盖已有数据），返回转换报告。

    - 旧配置为空：不写任何文件；
    - 已有全部 2.0 数据文件：不覆盖（旧数据有变化时在报告里说明）；
    - 部分文件缺失：只写缺失的文件（规则引用的目标 / 模板缺失时补齐已有文件），写之前备份旧数据快照。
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

    names = ("rules.json", "targets.json", "templates.json", "settings.json")
    missing = [name for name in names if not (data_path / name).exists()]
    if not missing:
        prev = _read_json(data_path / "migration_report.json")
        prev_fp = str(prev.get("fingerprint") or "") if isinstance(prev, dict) else ""
        report.migrated = False
        if prev_fp and prev_fp != report.fingerprint:
            report.reason = "2.0 数据已存在，未覆盖（旧数据与上次转换时不同；如需重新转换，请先备份并移除 rules.json 等数据文件）"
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

    written: list[str] = []

    # ---- 目标资源：已有文件时保留已有目标，只把旧规则里新出现的目标补进去 ----
    routes = copy.deepcopy(result.routes)
    existing_targets = _existing_list(data_path / "targets.json", "targets")
    if existing_targets is None:
        target_list = copy.deepcopy(result.targets)
        _atomic_write(data_path / "targets.json", {"version": DATA_VERSION, "targets": target_list})
        written.append("targets.json")
    else:
        target_list = existing_targets
        by_key = {
            (str(t.get("adapter") or ""), str(t.get("kind") or ""), str(t.get("value") or "")): str(t.get("id") or "")
            for t in target_list
        }
        new_targets = [t for t in result.targets if (t["adapter"], t["kind"], t["value"]) not in by_key]
        if new_targets:
            target_list.extend(copy.deepcopy(new_targets))
            for t in new_targets:
                by_key[(t["adapter"], t["kind"], t["value"])] = t["id"]
            _atomic_write(data_path / "targets.json", {"version": DATA_VERSION, "targets": target_list})
            written.append("targets.json")
        # 规则里的目标 id 换成已有目标的 id（同样的 平台+类型+编号 指向已有目标）
        id_map = {t["id"]: by_key[(t["adapter"], t["kind"], t["value"])] for t in result.targets if t["id"]}
        for r in routes:
            for t in r.get("targets") or []:
                if t.get("target_id") in id_map:
                    t["target_id"] = id_map[t["target_id"]]

    # ---- 模板：已有文件时保留已有模板；同名的旧模板不再重复写入 ----
    existing_templates = _existing_list(data_path / "templates.json", "templates")
    if existing_templates is None:
        template_list = copy.deepcopy(result.templates)
        _atomic_write(data_path / "templates.json", {"version": DATA_VERSION, "templates": template_list})
        written.append("templates.json")
    else:
        template_list = existing_templates
        existing_by_name = {str(t.get("name") or ""): str(t.get("id") or "") for t in template_list}
        name_to_existing: dict[str, str] = {}
        new_templates: list[dict] = []
        for t in result.templates:
            if t["name"] in existing_by_name:
                name_to_existing[t["name"]] = existing_by_name[t["name"]]
            elif t["id"] not in {str(x.get("id") or "") for x in template_list}:
                new_templates.append(copy.deepcopy(t))
                name_to_existing[t["name"]] = t["id"]
        if new_templates:
            template_list.extend(new_templates)
            _atomic_write(data_path / "templates.json", {"version": DATA_VERSION, "templates": template_list})
            written.append("templates.json")
        # 规则里的模板 id 换成已有模板的 id
        id_map = {t["id"]: name_to_existing[t["name"]] for t in result.templates if t["name"] in name_to_existing}
        for r in routes:
            for t in r.get("targets") or []:
                tid = t.get("template_id")
                if tid and tid in id_map:
                    t["template_id"] = id_map[tid]

    if "rules.json" in missing:
        _atomic_write(data_path / "rules.json", {"version": DATA_VERSION, "routes": routes})
        written.append("rules.json")
    if "settings.json" in missing:
        _atomic_write(data_path / "settings.json", {"version": DATA_VERSION, "settings": result.settings})
        written.append("settings.json")

    report.migrated = True
    report.reason = "已转换旧数据"
    report.files = written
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
    "convert_template",
    "convert_templates",
    "fingerprint",
    "load_migration_report",
    "migrate_legacy",
    "new_route_id",
    "parse_target",
    "target_resource_id",
    "template_id_for",
    "umo_of",
]

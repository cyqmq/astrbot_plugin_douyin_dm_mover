"""模板积木：归一化、排序、校验（与界面 / 后端同源规则，纯逻辑）。

积木结构：{id, type, kind, label?, url?, style?, value?, x, y}
- type = 粗分类（text / image / button / divider），kind = 细类型（内容语义）
- 同一 y 的连续 text/desc 合并为一行（空格分隔）
- 同一 y 的连续按钮合并为一行按钮（每行最多 5 个）
- 视频积木最多 1 个，且必须在第一位或最后一位
- 按钮积木最多 5 个，且必须在所有其他积木之后
"""

from __future__ import annotations

import uuid
from typing import Any

from .placeholders import unknown_placeholders

ROW_H = 44
BUTTON_STYLES = ("primary", "default", "success", "danger")
TEMPLATE_MODES = ("auto", "markdown", "media")

KIND_INFO: dict[str, dict[str, Any]] = {
    "text": {"type": "text", "label": "文本", "group": "text", "required": ("label",)},
    "title": {"type": "text", "label": "标题", "group": "text", "required": ("label",)},
    "desc": {"type": "text", "label": "描述", "group": "text", "required": ("label",)},
    "image": {"type": "image", "label": "转发的图片", "group": "media", "required": ()},
    "image_url": {"type": "image", "label": "自定义图片", "group": "media", "required": ("url",)},
    "video": {"type": "image", "label": "转发的视频", "group": "media", "required": ()},
    "video_url": {"type": "image", "label": "自定义视频", "group": "media", "required": ("url",)},
    "gif": {"type": "image", "label": "GIF 动图", "group": "media", "required": ("url",)},
    "button": {"type": "button", "label": "按钮", "group": "button", "required": ("label",)},
    "link": {"type": "button", "label": "链接按钮", "group": "button", "required": ("label",)},
    "divider": {"type": "divider", "label": "分割线", "group": "decor", "required": ()},
    "gap": {"type": "divider", "label": "间距", "group": "decor", "required": ()},
}
KIND_ORDER = tuple(KIND_INFO)

# 兼容旧数据：无 kind 时按 type + label 推断
_LEGACY_KIND_BY_LABEL = {
    "标题": "title",
    "描述文字": "desc",
    "视频": "video",
    "GIF动图": "gif",
    "链接按钮": "link",
    "间距": "gap",
}


def gen_block_id() -> str:
    return "c_" + uuid.uuid4().hex[:10]


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _kind_of(block: Any) -> str:
    return str(block.get("kind") or "") if isinstance(block, dict) else ""


def is_video_kind(kind: Any) -> bool:
    return kind in ("video", "video_url")


def is_button_kind(kind: Any) -> bool:
    return kind in ("button", "link")


def is_inline_text_kind(kind: Any) -> bool:
    return kind in ("text", "desc")


def same_row_cat(a: Any, b: Any) -> bool:
    """两个积木能否放在同一行：按钮 + 按钮，或 text/desc + text/desc。"""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    ka, kb = _kind_of(a), _kind_of(b)
    if is_button_kind(ka) and is_button_kind(kb):
        return True
    return is_inline_text_kind(ka) and is_inline_text_kind(kb)


def derive_kind(b: Any) -> str:
    src = b if isinstance(b, dict) else {}
    kind = src.get("kind")
    if kind and kind in KIND_INFO:
        return str(kind)
    legacy = _LEGACY_KIND_BY_LABEL.get(str(src.get("label") or ""))
    if legacy:
        return legacy
    if src.get("type") == "button":
        return "button"
    if src.get("type") == "image":
        return "image"
    if src.get("type") == "divider":
        return "divider"
    if kind == "heading":
        return "title"
    return "text"


def normalize_block(b: Any, idx: int = 0) -> dict:
    """补 id / kind / type / 默认属性；线性编辑器只保留顺序（y/x）。"""
    src = dict(b) if isinstance(b, dict) else {}
    kind = derive_kind(src)
    info = KIND_INFO[kind]
    out = dict(src)
    out["id"] = src.get("id") or gen_block_id()
    out["type"] = info["type"]
    out["kind"] = kind
    if is_button_kind(kind):
        if out.get("style") not in BUTTON_STYLES:
            out["style"] = "primary"
        if out.get("label") is None:
            out["label"] = ""
        if out.get("url") is None:
            out["url"] = ""
    elif kind == "gap":
        v = out.get("value")
        if v is None or v == "":
            out["value"] = 16
        else:
            out["value"] = _to_float(v, 0.0)
    elif "label" in info["required"] and out.get("label") is None:
        out["label"] = ""
    out.pop("width_cells", None)
    out["x"] = 0
    y = _to_float(out.get("y"), -1.0)
    out["y"] = y if y >= 0 else idx * ROW_H
    return out


def assign_order(blocks: list[dict]) -> list[dict]:
    """把数组顺序写回 y/x，保留「连续同类且同 y = 同一行」的分组。"""
    lst = [b for b in (blocks or []) if isinstance(b, dict)]
    orig_y = [_to_float(b.get("y"), 0.0) for b in lst]
    row = 0
    col = 0
    for i, b in enumerate(lst):
        if i > 0:
            same_row = same_row_cat(lst[i - 1], b) and orig_y[i] == orig_y[i - 1]
            if same_row:
                col += 1
            else:
                row += 1
                col = 0
        b["y"] = row * ROW_H
        b["x"] = col
        b.pop("width_cells", None)
    return lst


def normalize_blocks(blocks: Any) -> list[dict]:
    """按旧 (y, x) 顺序展开成线性顺序，并补齐字段。"""
    arr = [b for b in blocks if isinstance(b, dict)] if isinstance(blocks, list) else []
    indexed = list(enumerate(arr))
    indexed.sort(key=lambda item: (_to_float(item[1].get("y"), 0.0), _to_float(item[1].get("x"), 0.0), item[0]))
    ordered = [normalize_block(b, i) for i, (_, b) in enumerate(indexed)]
    # 块 id 在同一模板内必须唯一（界面用它做 key，重复会导致编辑串行）
    seen: set[str] = set()
    for b in ordered:
        if b["id"] in seen:
            b["id"] = gen_block_id()
        seen.add(b["id"])
    return assign_order(ordered)


def row_info(blocks: list[dict], i: int) -> dict:
    """第 i 块所在行的信息：{pos, total}（只有可同行积木且行内 > 1 时 total > 1）。"""
    lst = blocks if isinstance(blocks, list) else []
    if i < 0 or i >= len(lst) or not isinstance(lst[i], dict):
        return {"pos": 0, "total": 1}
    b = lst[i]
    start = i
    while start > 0 and same_row_cat(lst[start - 1], b) and _to_float(lst[start - 1].get("y")) == _to_float(b.get("y")):
        start -= 1
    end = i
    while end < len(lst) - 1 and same_row_cat(b, lst[end + 1]) and _to_float(lst[end + 1].get("y")) == _to_float(b.get("y")):
        end += 1
    return {"pos": i - start, "total": end - start + 1}


def validate_block(b: Any) -> str:
    """单个积木校验，返回中文错误说明；通过返回空字符串。"""
    if not isinstance(b, dict):
        return "非法积木类型: 空"
    kind = b.get("kind")
    info = KIND_INFO.get(kind) if isinstance(kind, str) else None
    if not info:
        return f"非法积木类型: {kind or '空'}"
    if b.get("type") != info["type"]:
        return f"积木 kind「{kind}」的 type 必须为「{info['type']}」"
    for key in info["required"]:
        v = b.get(key)
        if v is None or not str(v).strip():
            what = "内容" if key == "label" else ("地址" if key == "url" else key)
            return f"{info['label']}缺少{what}"
    if is_button_kind(kind) and b.get("style") is not None and str(b.get("style")) not in BUTTON_STYLES:
        return f"按钮颜色非法: {b.get('style')}"
    return ""


def validate_order(blocks: Any) -> list[str]:
    """顺序与数量约束校验，返回问题列表。"""
    lst = list(blocks) if isinstance(blocks, list) else []
    issues: list[str] = []
    for i, b in enumerate(lst):
        err = validate_block(b)
        if err:
            issues.append(f"第 {i + 1} 块：{err}")
        if not isinstance(b, dict) or not b.get("id"):
            issues.append(f"第 {i + 1} 块：缺少 id")

    vids = [i for i, b in enumerate(lst) if isinstance(b, dict) and is_video_kind(b.get("kind"))]
    if len(vids) > 1:
        issues.append("视频积木最多 1 个")
    if len(vids) == 1 and vids[0] not in (0, len(lst) - 1):
        issues.append("视频积木只能在第一位或最后一位")

    btns = [i for i, b in enumerate(lst) if isinstance(b, dict) and is_button_kind(b.get("kind"))]
    if len(btns) > 5:
        issues.append("按钮最多 5 个")
    if btns:
        first = btns[0]
        if any(isinstance(b, dict) and not is_button_kind(b.get("kind")) for b in lst[first:]):
            issues.append("按钮必须位于所有其他积木之后")

    row_count = 0
    prev_y: float | None = None
    for b in lst:
        if isinstance(b, dict) and is_button_kind(b.get("kind")):
            y = _to_float(b.get("y"), 0.0)
            row_count = row_count + 1 if (prev_y is not None and y == prev_y) else 1
            prev_y = y
            if row_count > 5:
                issues.append("按钮每行最多 5 个")
        else:
            row_count = 0
            prev_y = None
    return issues


def _as_template_dict(t: Any) -> dict | None:
    if isinstance(t, dict):
        return t
    to_dict = getattr(t, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    return None


def validate_template(t: Any) -> list[str]:
    """校验单个模板（Template 或 dict），返回问题列表。"""
    data = _as_template_dict(t)
    if data is None:
        return ["未选择模板"]
    issues: list[str] = []
    if not str(data.get("name") or "").strip():
        issues.append("模板名称不能为空")
    if (data.get("mode") or "auto") not in TEMPLATE_MODES:
        issues.append("模板类型必须为 auto/markdown/media")
    issues.extend(validate_order(data.get("blocks") or []))
    return issues


def validate_templates(templates: Any) -> list[str]:
    """校验模板列表：重复 id、重复名称与单个模板问题（带模板名前缀）。"""
    lst = list(templates) if isinstance(templates, list) else []
    issues: list[str] = []
    seen_ids: set[str] = set()
    for t in lst:
        data = _as_template_dict(t) or {}
        tid = str(data.get("id") or "")
        name = str(data.get("name") or "未命名")
        if not tid:
            issues.append(f"{name}：缺少 id")
        elif tid in seen_ids:
            issues.append(f"{name}：模板 id 重复（{tid}）")
        seen_ids.add(tid)
        for err in validate_template(data):
            issues.append(f"{name}：{err}")
    return issues


def template_warnings(t: Any) -> list[str]:
    """非阻断提示（不影响保存）：未知占位符、重复块 id。

    与 validate_template 的区别：validate 的问题会阻止保存；这里的提示只是提醒，
    比如占位符拼错了（渲染时会原样显示），界面可以在预览旁标黄。
    """
    data = _as_template_dict(t)
    if data is None:
        return []
    notes: list[str] = []
    blocks = [b for b in (data.get("blocks") or []) if isinstance(b, dict)]
    seen: set[str] = set()
    dup_ids: list[str] = []
    unknown: list[str] = []
    for i, b in enumerate(blocks):
        bid = str(b.get("id") or "")
        if bid and bid in seen and bid not in dup_ids:
            dup_ids.append(bid)
        seen.add(bid)
        for field in ("label", "url"):
            for name in unknown_placeholders(str(b.get(field) or "")):
                if name not in unknown:
                    unknown.append(name)
    if dup_ids:
        notes.append(f"积木编号重复：{'、'.join(dup_ids)}")
    if unknown:
        notes.append("未知占位符（会原样显示）：" + "、".join("{" + n + "}" for n in unknown))
    return notes


def normalize_template(t: Any) -> dict:
    data = _as_template_dict(t) or {}
    mode = str(data.get("mode") or "auto")
    return {
        **data,
        "id": data.get("id") or ("tpl_" + uuid.uuid4().hex[:10]),
        "name": data.get("name") or "未命名模板",
        "mode": mode if mode in TEMPLATE_MODES else "auto",
        "blocks": normalize_blocks(data.get("blocks")),
    }


def normalize_templates(templates: Any) -> list[dict]:
    return [normalize_template(t) for t in (templates if isinstance(templates, list) else [])]

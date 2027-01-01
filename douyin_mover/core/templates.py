"""消息模板（纯逻辑）：流式纵向布局 + Row 行容器 + 语义积木的校验、渲染、预设与默认模板。

新模型：
- 模板.blocks 是纵向顺序的积木列表；`column` 纵向容器、`row` 行容器可嵌套；
- 语义积木：text / title / desc / image / video / voice / button / link / divider / gap /
  source / time / nickname / group / info（信息行）；
- 占位符统一写成 `${name}`，可用清单见 PLACEHOLDERS；
- 内置默认模板（DEFAULT_TEMPLATE_ID）等价于 2.0 之前的固定格式，不配模板也能发；
- 校验分两级：硬错误（阻止启用/发送，带积木定位与修复提示）与软警告（可以保存草稿）；
- 校验失败返回 {path, block_id, code, message, expected, severity}，界面可直接定位到积木。

旧版的固定坐标（x/y）、固定行高、二维画布不在这里：迁移时只保留积木顺序与同行分组。
"""

from __future__ import annotations

import copy
import re
from datetime import datetime
from typing import Any

from .model import IncomingMessage, Media, RenderedMessage, Source, Template, new_id

SOURCE_LABEL = "抖音"
GROUP_LABEL = "抖音群"
UNKNOWN_USER = "未知用户"
UNKNOWN_GROUP = "未知群聊"

DEFAULT_TEMPLATE_ID = "tpl_default"
DEFAULT_TEMPLATE_NAME = "默认模板"

# 占位符清单：键是 ${name} 里的 name
PLACEHOLDERS: dict[str, str] = {
    "source": "来源平台（抖音）",
    "time": "消息时间（时:分）",
    "nickname": "发送者昵称",
    "group": "群名（私聊为空）",
    "title": "标题（视频卡 / 图集才有）",
    "desc": "正文 / 描述",
    "body": "正文原文",
    "link": "链接",
    "image": "图片地址",
    "video": "视频地址",
    "voice": "语音地址",
}
PLACEHOLDER_NAMES: tuple[str, ...] = tuple(PLACEHOLDERS)
PLACEHOLDER_LIST_TEXT = "、".join(f"${{{k}}}" for k in PLACEHOLDER_NAMES)

BLOCK_TYPES: dict[str, str] = {
    "text": "文本",
    "title": "标题",
    "desc": "描述",
    "image": "图片",
    "video": "视频",
    "voice": "语音",
    "button": "按钮",
    "link": "链接",
    "divider": "分割线",
    "gap": "间距",
    "source": "来源平台",
    "time": "时间",
    "nickname": "发送者昵称",
    "group": "群名",
    "info": "信息行",
    "column": "纵向容器",
    "row": "行容器",
}
CONTAINER_TYPES = ("column", "row")
ROW_CHILD_TYPES = ("text", "title", "desc", "source", "time", "nickname", "group", "link", "info", "button")
FLOW_TYPES = tuple(k for k in BLOCK_TYPES if k not in ("row", "button"))
# 行容器里不能放的东西：容器、媒体、装饰（按钮只能放在纵向流程的末尾）
BUTTON_STYLES = ("primary", "default", "success", "danger")
MAX_BUTTONS_PER_ROW = 5
MAX_GAP = 64
DEFAULT_GAP = 12

_PLACEHOLDER_RE = re.compile(r"\$\{([^{}]*)\}")
_LEGACY_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")
_LEGACY_PLACEHOLDER_MAP = {
    "source": "source",
    "peer_name": "nickname",
    "time": "time",
    "title": "title",
    "desc": "desc",
    "link": "link",
    "image_url": "image",
    "video_url": "video",
}

_MEDIA_TYPES = ("image", "emoji", "video")

__all__ = [
    "BLOCK_TYPES",
    "BUTTON_STYLES",
    "DEFAULT_TEMPLATE_ID",
    "DEFAULT_TEMPLATE_NAME",
    "MAX_BUTTONS_PER_ROW",
    "PLACEHOLDERS",
    "PLACEHOLDER_NAMES",
    "PRESETS",
    "convert_legacy_placeholders",
    "default_template",
    "headline_text",
    "message_context",
    "preset_by_id",
    "render_template",
    "sample_message",
    "split_issues",
    "template_for_platform",
    "template_from_preset",
    "validate_template",
]


# ============================================================
# 内置默认模板与预设
# ============================================================


def default_template() -> Template:
    """内置默认模板：等价于 2.0 之前的固定格式（不配模板也能发）。"""
    return Template(
        id=DEFAULT_TEMPLATE_ID,
        name=DEFAULT_TEMPLATE_NAME,
        builtin=True,
        blocks=[
            {"id": "b_info", "type": "info"},
            {"id": "b_title", "type": "title", "text": "${title}"},
            {"id": "b_desc", "type": "desc", "text": "${desc}"},
            {"id": "b_link", "type": "link", "text": "${link}"},
            {"id": "b_voice", "type": "voice"},
        ],
    )


PRESETS: list[dict[str, Any]] = [
    {
        "id": "group_card",
        "name": "群消息卡",
        "description": "顶部信息行 + 分割线，适合把抖音群聊消息搬到 QQ 群",
        "blocks": [
            {"id": "b_info", "type": "info"},
            {"id": "b_divider", "type": "divider"},
            {"id": "b_title", "type": "title", "text": "${title}"},
            {"id": "b_desc", "type": "desc", "text": "${desc}"},
            {"id": "b_link", "type": "link", "text": "${link}"},
            {"id": "b_voice", "type": "voice"},
        ],
    },
    {
        "id": "video_card",
        "name": "视频分享卡",
        "description": "封面图 + 标题 + 描述 + 链接 + 打开视频按钮",
        "blocks": [
            {"id": "b_image", "type": "image", "source": "media", "url": ""},
            {"id": "b_title", "type": "title", "text": "${title}"},
            {"id": "b_desc", "type": "desc", "text": "${desc}"},
            {"id": "b_link", "type": "link", "text": "${link}"},
            {
                "id": "b_actions",
                "type": "row",
                "children": [
                    {"id": "b_btn_open", "type": "button", "label": "打开视频", "url": "${link}", "style": "primary"}
                ],
            },
        ],
    },
    {
        "id": "text_alert",
        "name": "纯文本提醒",
        "description": "一行来源 · 昵称 · 时间，加上正文和链接，最省流量",
        "blocks": [
            {"id": "b_text", "type": "text", "text": "${source} · ${nickname} · ${time}"},
            {"id": "b_desc", "type": "desc", "text": "${desc}"},
            {"id": "b_link", "type": "link", "text": "${link}"},
        ],
    },
]


def preset_by_id(preset_id: str) -> dict[str, Any] | None:
    for p in PRESETS:
        if p["id"] == preset_id:
            return p
    return None


def template_from_preset(preset_id: str, *, name: str = "", tid: str = "") -> Template | None:
    """按预设新建一个模板（积木 id 重新生成，互不冲突）。"""
    preset = preset_by_id(preset_id)
    if preset is None:
        return None
    blocks = _clone_blocks(copy.deepcopy(preset["blocks"]))
    return Template(
        id=tid or new_id("tpl"),
        name=(name or preset["name"]).strip(),
        blocks=blocks,
        preset=preset_id,
    )


def _clone_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """复制积木并保证每块都有唯一 id。"""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in blocks or []:
        if not isinstance(raw, dict):
            continue
        b = dict(raw)
        bid = str(b.get("id") or "").strip()
        if not bid or bid in seen:
            bid = new_id("b")
        seen.add(bid)
        b["id"] = bid
        if isinstance(b.get("children"), list):
            b["children"] = _clone_blocks(b["children"])
            for child in b["children"]:
                seen.add(child["id"])
        out.append(b)
    return out


# ============================================================
# 占位符
# ============================================================


def convert_legacy_placeholders(text: Any) -> str:
    """旧版 `{source}` 写法 → 新版 `${source}`；认不出的 `{xxx}` 原样保留。"""
    s = str(text or "")

    def repl(m: re.Match[str]) -> str:
        key = _LEGACY_PLACEHOLDER_MAP.get(m.group(1))
        return "${" + key + "}" if key else m.group(0)

    return _LEGACY_PLACEHOLDER_RE.sub(repl, s)


def _substitute(text: Any, ctx: dict[str, str]) -> str:
    return _PLACEHOLDER_RE.sub(lambda m: str(ctx.get(m.group(1), "") or ""), str(text or ""))


def _unknown_placeholders(text: Any) -> list[str]:
    return sorted({m.group(1) for m in _PLACEHOLDER_RE.finditer(str(text or "")) if m.group(1) not in PLACEHOLDERS})


# ============================================================
# 校验
# ============================================================


def _issue(
    *,
    path: str,
    block_id: str,
    severity: str,
    code: str,
    message: str,
    expected: Any = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "path": path,
        "block_id": block_id,
        "severity": severity,
        "code": code,
        "message": message,
    }
    if expected is not None:
        out["expected"] = expected
    return out


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _blocks_of(tpl: Any) -> tuple[list[dict[str, Any]], str, bool]:
    """取出 blocks 列表、模板名、是否内置模板。"""
    if isinstance(tpl, Template):
        return list(tpl.blocks or []), tpl.name, bool(tpl.builtin)
    if isinstance(tpl, dict):
        raw = tpl.get("blocks")
        return (list(raw) if isinstance(raw, list) else []), str(tpl.get("name") or ""), bool(tpl.get("builtin", False))
    return [], "", False


def validate_template(
    tpl: Any,
    *,
    platform_type: str = "",
    max_media: int = 0,
    max_length: int = 1000,
    require_name: bool = True,
) -> list[dict[str, Any]]:
    """校验模板，返回问题列表（每条带 path / block_id / severity / code / message / expected）。

    severity = "error"：硬错误，阻止启用 / 发送；"warning"：软警告，可以保存草稿。
    platform_type 是目标平台的类型（如 qq_official / aiocqhttp）：QQ 官方机器人媒体数强制锁 1；
    max_media 是其它平台每条消息的媒体上限（0 = 不限制，由调用方按设置传入）。
    """
    blocks, name, _builtin = _blocks_of(tpl)
    issues: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    official = str(platform_type or "").lower().startswith("qq_official")

    if require_name and not str(name or "").strip():
        issues.append(
            _issue(path="name", block_id="", severity="error", code="missing_name", message="模板名称不能为空")
        )

    def check_text(value: Any, path: str, bid: str, field: str, *, required: bool = False) -> None:
        if value is None:
            value = ""
        if not isinstance(value, str):
            issues.append(
                _issue(
                    path=path,
                    block_id=bid,
                    severity="error",
                    code="invalid_field",
                    message=f"第 {path} 处的「{field}」必须是文字",
                    expected="string",
                )
            )
            return
        if required and not value.strip():
            issues.append(
                _issue(
                    path=path,
                    block_id=bid,
                    severity="error",
                    code="missing_field",
                    message=f"第 {path} 处缺少「{field}」",
                    expected="非空文字",
                )
            )
            return
        unknown = _unknown_placeholders(value)
        if unknown:
            names = "、".join(f"${{{u}}}" for u in unknown)
            issues.append(
                _issue(
                    path=path,
                    block_id=bid,
                    severity="error",
                    code="unknown_placeholder",
                    message=f"未知占位符 {names}，可用占位符：{PLACEHOLDER_LIST_TEXT}",
                    expected=list(PLACEHOLDER_NAMES),
                )
            )

    def walk(raw: Any, path: str, parent: str) -> None:
        if not isinstance(raw, dict):
            issues.append(
                _issue(path=path, block_id="", severity="error", code="invalid_block", message=f"{path} 不是有效的积木")
            )
            return
        btype = str(raw.get("type") or "").strip()
        bid = str(raw.get("id") or "").strip()
        if not bid:
            issues.append(
                _issue(
                    path=path,
                    block_id="",
                    severity="error",
                    code="missing_block_id",
                    message=f"{path} 处的积木缺少 id",
                    expected="唯一 id",
                )
            )
        elif bid in seen_ids:
            issues.append(
                _issue(
                    path=path,
                    block_id=bid,
                    severity="error",
                    code="duplicate_block_id",
                    message=f"积木 id「{bid}」重复了",
                    expected="唯一 id",
                )
            )
        else:
            seen_ids.add(bid)
        if btype not in BLOCK_TYPES:
            issues.append(
                _issue(
                    path=path,
                    block_id=bid,
                    severity="error",
                    code="invalid_block",
                    message=f"无法识别的积木类型「{btype or '空'}」",
                    expected=list(BLOCK_TYPES),
                )
            )
            return
        if parent == "row" and btype not in ROW_CHILD_TYPES:
            issues.append(
                _issue(
                    path=path,
                    block_id=bid,
                    severity="error",
                    code="invalid_child",
                    message=f"行容器里不能放「{BLOCK_TYPES[btype]}」，只能放文字、占位符、链接或按钮",
                    expected=list(ROW_CHILD_TYPES),
                )
            )
            return
        if parent == "" and btype == "button":
            # 顶层单个按钮是允许的（必须放在最后），不用提示
            pass

        if btype == "text":
            check_text(raw.get("text"), path, bid, "文本内容")
        elif btype in ("title", "desc", "link"):
            check_text(raw.get("text", ""), path, bid, "文字")
        elif btype in ("image", "video"):
            source = str(raw.get("source") or "media")
            if source not in ("media", "url"):
                issues.append(
                    _issue(
                        path=path,
                        block_id=bid,
                        severity="error",
                        code="invalid_field",
                        message="图片来源只能是「转发的媒体」或「自定义地址」",
                        expected=["media", "url"],
                    )
                )
            elif source == "url":
                check_text(raw.get("url"), path, bid, "地址", required=True)
        elif btype == "voice":
            source = str(raw.get("source") or "media")
            if source == "url":
                check_text(raw.get("url"), path, bid, "地址", required=True)
        elif btype == "button":
            check_text(raw.get("label"), path, bid, "按钮文字", required=True)
            check_text(raw.get("url", ""), path, bid, "跳转链接")
            style = str(raw.get("style") or "primary")
            if style not in BUTTON_STYLES:
                issues.append(
                    _issue(
                        path=path,
                        block_id=bid,
                        severity="error",
                        code="invalid_field",
                        message=f"按钮颜色「{style}」不支持",
                        expected=list(BUTTON_STYLES),
                    )
                )
        elif btype == "gap":
            size = raw.get("size", DEFAULT_GAP)
            if not _is_int(size) or size < 0 or size > MAX_GAP:
                issues.append(
                    _issue(
                        path=path,
                        block_id=bid,
                        severity="error",
                        code="invalid_field",
                        message=f"间距必须是 0–{MAX_GAP} 之间的整数",
                        expected=f"0–{MAX_GAP}",
                    )
                )
        elif btype in CONTAINER_TYPES:
            children = raw.get("children")
            if not isinstance(children, list):
                issues.append(
                    _issue(
                        path=path,
                        block_id=bid,
                        severity="error",
                        code="invalid_field",
                        message=f"{BLOCK_TYPES[btype]}缺少子积木列表",
                        expected="children 列表",
                    )
                )
                return
            if not children:
                issues.append(
                    _issue(
                        path=path,
                        block_id=bid,
                        severity="warning",
                        code="empty_container",
                        message=f"{BLOCK_TYPES[btype]}里还没有积木",
                    )
                )
            for i, child in enumerate(children):
                walk(child, f"{path}.children[{i}]", btype)

    for i, raw in enumerate(blocks):
        walk(raw, f"blocks[{i}]", "")

    # ---- 顺序与数量约束（把 column 展开成纵向流程，row 算作一项）----
    flow: list[dict[str, Any]] = []  # {kind: "block"|"button"|"button_row", path, block_id, raw, buttons}

    def collect(items: list[Any], base: str) -> None:
        for i, raw in enumerate(items):
            if not isinstance(raw, dict):
                continue
            path = f"{base}[{i}]"
            bid = str(raw.get("id") or "")
            btype = str(raw.get("type") or "")
            if btype == "column":
                children = raw.get("children")
                if isinstance(children, list):
                    collect(children, f"{path}.children")
                continue
            if btype == "row":
                children = [c for c in (raw.get("children") or []) if isinstance(c, dict)]
                buttons = [c for c in children if str(c.get("type") or "") == "button"]
                if buttons and len(buttons) != len(children):
                    issues.append(
                        _issue(
                            path=path,
                            block_id=bid,
                            severity="error",
                            code="button_row_mixed",
                            message="按钮行里只能放按钮，文字请放到按钮行上面",
                            expected="只含按钮的 row",
                        )
                    )
                if len(buttons) > MAX_BUTTONS_PER_ROW:
                    issues.append(
                        _issue(
                            path=path,
                            block_id=bid,
                            severity="error",
                            code="buttons_per_row",
                            message=f"按钮每行最多 {MAX_BUTTONS_PER_ROW} 个，这一行有 {len(buttons)} 个",
                            expected=MAX_BUTTONS_PER_ROW,
                        )
                    )
                flow.append(
                    {
                        "kind": "button_row" if buttons else "block",
                        "path": path,
                        "block_id": bid,
                        "raw": raw,
                        "buttons": len(buttons),
                    }
                )
                continue
            if btype == "button":
                flow.append({"kind": "button", "path": path, "block_id": bid, "raw": raw, "buttons": 1})
                continue
            flow.append({"kind": "block", "path": path, "block_id": bid, "raw": raw, "buttons": 0})

    collect(blocks, "blocks")

    videos = [f for f in flow if str(f["raw"].get("type") or "") == "video"]
    if len(videos) > 1:
        for f in videos[1:]:
            issues.append(
                _issue(
                    path=f["path"],
                    block_id=f["block_id"],
                    severity="error",
                    code="video_count",
                    message=f"视频积木最多 1 个，这里有 {len(videos)} 个",
                    expected=1,
                )
            )
    elif len(videos) == 1:
        first_or_last = videos[0] is flow[0] or videos[0] is flow[-1]
        if not first_or_last:
            issues.append(
                _issue(
                    path=videos[0]["path"],
                    block_id=videos[0]["block_id"],
                    severity="error",
                    code="video_position",
                    message="视频积木只能放在第一位或最后一位",
                    expected="first_or_last",
                )
            )

    seen_button = False
    for f in flow:
        is_button = f["kind"] in ("button", "button_row")
        if is_button:
            seen_button = True
            continue
        if seen_button:
            issues.append(
                _issue(
                    path=f["path"],
                    block_id=f["block_id"],
                    severity="error",
                    code="button_position",
                    message="按钮必须放在所有其他积木的最后面",
                    expected="last",
                )
            )

    media_blocks = [f for f in flow if str(f["raw"].get("type") or "") in ("image", "video")]
    limit = 1 if official else max(0, int(max_media or 0))
    if limit and len(media_blocks) > limit:
        for f in media_blocks[limit:]:
            tip = "QQ 官方机器人每条消息只能带 1 个图片或视频" if official else f"当前 QQ 通道每条消息最多带 {limit} 个媒体"
            issues.append(
                _issue(
                    path=f["path"],
                    block_id=f["block_id"],
                    severity="error",
                    code="media_limit",
                    message=f"图片和视频共 {len(media_blocks)} 个，超过上限：{tip}",
                    expected=limit,
                )
            )

    # ---- 软警告：空模板 / 没有内容积木 / 文字过长 ----
    if not blocks:
        issues.append(
            _issue(path="blocks", block_id="", severity="warning", code="empty_template", message="模板里还没有任何积木")
        )
    else:
        has_content = any(
            str(f["raw"].get("type") or "") not in ("gap", "divider") for f in flow
        )
        if not has_content:
            issues.append(
                _issue(
                    path="blocks",
                    block_id="",
                    severity="warning",
                    code="no_content",
                    message="模板里没有能显示内容的积木（只有间距或分割线）",
                )
            )
    if blocks:
        rendered = render_template({"blocks": blocks}, sample_message(), max_length=0)
        if rendered is not None and max_length and len(rendered.text) > max_length:
            issues.append(
                _issue(
                    path="blocks",
                    block_id="",
                    severity="warning",
                    code="text_too_long",
                    message=f"模板渲染后的文字约 {len(rendered.text)} 字，超过单条上限 {max_length} 字，发送时会按换行拆成多条",
                    expected=f"≤ {max_length} 字",
                )
            )
    return issues


def split_issues(issues: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把问题分成（硬错误, 软警告）。"""
    errors = [i for i in issues if i.get("severity") == "error"]
    warnings = [i for i in issues if i.get("severity") != "error"]
    return errors, warnings


def template_for_platform(
    tpl: Any,
    *,
    platform_type: str = "",
    max_media: int = 0,
    max_length: int = 1000,
) -> tuple[Any, list[dict[str, Any]]]:
    """发送/启用前用：校验模板；有硬错误时回退内置默认模板，返回 (要用的模板, 硬错误列表)。"""
    errors, _warnings = split_issues(
        validate_template(tpl, platform_type=platform_type, max_media=max_media, max_length=max_length, require_name=False)
    )
    if errors:
        return default_template(), errors
    return tpl, []


# ============================================================
# 渲染
# ============================================================


def _clock(ts: float) -> str:
    try:
        t = datetime.fromtimestamp(ts) if ts else datetime.now()
    except (OSError, OverflowError, ValueError):
        t = datetime.now()
    return t.strftime("%H:%M")


def message_context(msg: IncomingMessage) -> dict[str, str]:
    """消息 → 占位符取值。名字取不到时显示「未知用户」，绝不把账号编号当名字。"""
    src = msg.source
    is_group = src.kind == "group"
    group = (src.chat_name or "").strip() if is_group else ""
    if is_group:
        nickname = (src.sender_name or "").strip() or UNKNOWN_USER
    else:
        nickname = (src.chat_name or src.sender_name or "").strip() or UNKNOWN_USER
    images = [m.url for m in msg.media if m.type in ("image", "emoji") and m.url]
    videos = [m.url for m in msg.media if m.type == "video" and m.url]
    voices = [m.url for m in msg.media if m.type == "voice" and m.url]
    title = (msg.title or "").strip()
    body = (msg.text or "").strip()
    return {
        "source": SOURCE_LABEL,
        "time": _clock(msg.ts),
        "nickname": nickname,
        "group": group,
        "title": title,
        "desc": body,
        "body": body,
        "link": (msg.link or "").strip(),
        "image": images[0] if images else "",
        "video": videos[0] if videos else "",
        "voice": voices[0] if voices else "",
    }


def headline_text(msg: IncomingMessage) -> str:
    """信息行文字：[抖音] 昵称 · 时:分 / [抖音群] 群名 · 昵称 · 时:分。"""
    return _headline(message_context(msg), msg)


def _headline(ctx: dict[str, str], msg: IncomingMessage) -> str:
    when = ctx.get("time", "")
    if msg.source.kind == "group":
        group = ctx.get("group") or UNKNOWN_GROUP
        sender = ctx.get("nickname") or UNKNOWN_USER
        return f"[{GROUP_LABEL}] {group} · {sender} · {when}"
    peer = ctx.get("nickname") or UNKNOWN_USER
    return f"[{SOURCE_LABEL}] {peer} · {when}"


def _truncate(text: str, limit: int) -> str:
    if limit and limit > 0 and len(text) > limit:
        return text[: max(0, limit - 1)] + "…"
    return text


def _collect_media(msg: IncomingMessage, kind: str) -> list[Media]:
    out: list[Media] = []
    for m in msg.media:
        if m.type not in _MEDIA_TYPES or not m.url:
            continue
        if kind == "image" and m.type not in ("image", "emoji"):
            continue
        if kind == "video" and m.type != "video":
            continue
        out.append(m)
    return out


def render_template(
    tpl: Any,
    msg: IncomingMessage,
    *,
    max_length: int = 1000,
    include_all_media: bool = False,
) -> RenderedMessage | None:
    """按模板把一条消息排成要发出去的内容；没有任何内容可发时返回 None。

    include_all_media=True 时（内置默认模板用）：消息里的图片 / 表情 / 视频全部附上，
    等价于 2.0 之前「固定格式」的行为；自定义模板则按模板里的图片 / 视频积木决定。
    """
    blocks, _name, builtin = _blocks_of(tpl)
    ctx = message_context(msg)
    media: list[Media] = []
    seen_urls: set[str] = set()

    def add_media(item: Media) -> None:
        if not item.url or item.url in seen_urls:
            return
        seen_urls.add(item.url)
        media.append(item)

    if include_all_media or builtin:
        # 内置默认模板：图片 / 表情 / 视频全部附上（等价于 2.0 之前的固定格式）
        for item in msg.media:
            if item.type in _MEDIA_TYPES:
                add_media(item)

    def button_text(raw: dict[str, Any]) -> str:
        label = _substitute(raw.get("label"), ctx).strip()
        url = _substitute(raw.get("url", "") or "${link}", ctx).strip()
        if label and url:
            return f"{label}：{url}"
        return label or url

    def render_one(raw: Any) -> list[str]:
        if not isinstance(raw, dict):
            return []
        btype = str(raw.get("type") or "")
        if btype == "column":
            lines: list[str] = []
            for child in raw.get("children") or []:
                lines.extend(render_one(child))
            return lines
        if btype == "row":
            parts: list[str] = []
            for child in raw.get("children") or []:
                if not isinstance(child, dict):
                    continue
                if str(child.get("type") or "") == "button":
                    txt = button_text(child)
                    if txt:
                        parts.append(txt)
                    continue
                sub = render_one(child)
                parts.extend(x for x in sub if x.strip())
            joined = " ".join(parts).strip()
            return [joined] if joined else []
        def line(text: str) -> list[str]:
            # 占位符取到空值（例如私聊没有标题、普通消息没有链接）时不产生空行
            return [text] if text.strip() else []

        if btype == "text":
            return line(_substitute(raw.get("text"), ctx))
        if btype == "title":
            return line(_substitute(raw.get("text") if raw.get("text") is not None else "${title}", ctx))
        if btype == "desc":
            text = _substitute(raw.get("text") if raw.get("text") is not None else "${desc}", ctx)
            if text.strip() and text.strip() == ctx.get("title", "").strip():
                return []  # 描述和标题一样时不重复发
            return line(text)
        if btype == "link":
            return line(_substitute(raw.get("text") if raw.get("text") is not None else "${link}", ctx))
        if btype == "source":
            return line(ctx.get("source", ""))
        if btype == "time":
            return line(ctx.get("time", ""))
        if btype == "nickname":
            return line(ctx.get("nickname", ""))
        if btype == "group":
            return line(ctx.get("group", ""))
        if btype == "info":
            return [_headline(ctx, msg)]
        if btype == "divider":
            return ["———"]
        if btype == "gap":
            return [""]
        if btype == "button":
            return [button_text(raw)]
        if btype in ("image", "video"):
            if str(raw.get("source") or "media") == "url":
                url = _substitute(raw.get("url"), ctx).strip()
                if url:
                    add_media(Media(type="image" if btype == "image" else "video", url=url))
            else:
                for m in _collect_media(msg, btype):
                    add_media(m)
            return []
        if btype == "voice":
            if str(raw.get("source") or "media") == "url":
                url = _substitute(raw.get("url"), ctx).strip()
                return [f"语音：{url}"] if url else []
            return [f"语音：{m.url}" for m in msg.media if m.type == "voice" and m.url]
        return []

    lines: list[str] = []
    for raw in blocks:
        lines.extend(render_one(raw))

    text = "\n".join(lines).strip("\n")
    if not text.strip() and not media:
        return None
    return RenderedMessage(text=_truncate(text, max_length), media=media)


def sample_message() -> IncomingMessage:
    """模板预览用的示例消息。"""
    return IncomingMessage(
        id="sample:m1",
        source=Source(kind="private", chat_id="sample_u", chat_name="阿明"),
        kind="video_card",
        text="这是一条示例正文，用来预览模板排版。",
        title="示例标题",
        link="https://www.douyin.com/video/123456789",
        media=[
            Media(type="image", url="https://example.invalid/cover.jpg"),
            Media(type="video", url="https://example.invalid/video.mp4"),
        ],
        ts=1767250320.0,
    )

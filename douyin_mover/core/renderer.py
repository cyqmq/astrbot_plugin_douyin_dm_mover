"""渲染器：模板 + 消息 → 可发送内容（预览与实际发送同源，纯逻辑）。

占位符：
  {source}    来源平台名（固定「抖音」）
  {peer_name} 对方昵称（私聊 = 好友昵称；群聊 = 群成员昵称）
  {time}      消息时间 HH:MM
  {title}     卡片标题
  {text}      消息正文
  {desc}      描述（正文优先，没有则用标题；兼容旧模板的 {desc} 占位符）
  {link}      原链接
  {image_url} 第一张图片地址
  {video_url} 第一段视频地址
未知占位符原样保留。

渲染规则：
  - 文本 / 描述块：输出文本；同一 y 的连续文本块用空格合并成一行
  - 标题块：Markdown 模式输出「# 标题」，否则纯文本
  - 图片 / 视频块：解析出媒体（没有地址就跳过）；同一 y 的按钮合并为按钮行
  - 按钮 / 链接块：Markdown 模式输出为按钮（没有链接就跳过）；纯文本模式输出「按钮文字：链接」
  - 分割线：Markdown 模式「---」，否则「———」；间距块跳过
  - 模板 mode=media：只输出媒体；mode=markdown：强制 Markdown；mode=auto：按调用方传入的 markdown 决定
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .model import Button, IncomingMessage, Media, RenderedMessage, Template
from .placeholders import PLACEHOLDER_KEYS, PLACEHOLDER_LABELS, fill_placeholders
from .templates import BUTTON_STYLES, derive_kind, is_button_kind, is_inline_text_kind

SOURCE_LABEL = "抖音"
MEDIA_KINDS = ("image", "image_url", "video", "video_url", "gif")

__all__ = [
    "MEDIA_KINDS",
    "PLACEHOLDER_KEYS",
    "PLACEHOLDER_LABELS",
    "SOURCE_LABEL",
    "build_context",
    "fill_placeholders",
    "render_template",
]


def build_context(msg: IncomingMessage) -> dict[str, str]:
    """消息 → 占位符上下文（全部为字符串，缺失为空串）。"""
    src = msg.source
    if src.kind == "private":
        peer = src.chat_name or src.sender_name or "未知用户"
    else:
        peer = src.sender_name or src.chat_name or "未知用户"
    try:
        t = datetime.fromtimestamp(msg.ts) if msg.ts else datetime.now()
    except (OSError, OverflowError, ValueError):
        t = datetime.now()
    images = [m.url for m in msg.media if m.type in ("image", "emoji") and m.url]
    videos = [m.url for m in msg.media if m.type == "video" and m.url]
    body = msg.text or ""
    return {
        "source": SOURCE_LABEL,
        "peer_name": peer,
        "time": t.strftime("%H:%M"),
        "title": msg.title or "",
        "text": body,
        "desc": body or msg.title or "",
        "link": msg.link or "",
        "image_url": images[0] if images else "",
        "video_url": videos[0] if videos else "",
    }


def _num(value: Any) -> float:
    try:
        return float(value) if value not in (None, "") else 0.0
    except (TypeError, ValueError):
        return 0.0


def _sorted_blocks(blocks: list[dict]) -> list[dict]:
    indexed = [(i, b) for i, b in enumerate(blocks) if isinstance(b, dict)]
    indexed.sort(key=lambda item: (_num(item[1].get("y")), _num(item[1].get("x")), item[0]))
    return [b for _, b in indexed]


def _truncate(text: str, limit: int) -> str:
    if limit and limit > 0 and len(text) > limit:
        return text[: max(0, limit - 1)] + "…"
    return text


def _media_from_block(b: dict, ctx: dict[str, str], msg: IncomingMessage) -> list[Media]:
    kind = str(b.get("kind") or "")
    if kind == "image":
        return [Media(type="image", url=m.url, cover=m.cover) for m in msg.media if m.type == "image" and m.url]
    if kind == "video":
        return [Media(type="video", url=m.url, cover=m.cover) for m in msg.media if m.type == "video" and m.url]
    if kind in ("image_url", "gif"):
        url = fill_placeholders(str(b.get("url") or ""), ctx).strip()
        return [Media(type="image", url=url)] if url else []
    if kind == "video_url":
        url = fill_placeholders(str(b.get("url") or ""), ctx).strip()
        return [Media(type="video", url=url)] if url else []
    return []


def _text_from_block(b: dict, ctx: dict[str, str], markdown: bool) -> str:
    kind = str(b.get("kind") or "")
    label = fill_placeholders(str(b.get("label") or ""), ctx).strip()
    if kind in ("text", "desc"):
        return label
    if kind == "title":
        if not label:
            return ""
        return f"# {label}" if markdown else label
    if kind == "divider":
        return "---" if markdown else "———"
    return label


def _button_from_block(b: dict, ctx: dict[str, str]) -> Button | None:
    label = fill_placeholders(str(b.get("label") or ""), ctx).strip() or "按钮"
    url = fill_placeholders(str(b.get("url") or "{link}"), ctx).strip()
    if not url:
        return None
    style = str(b.get("style") or "primary")
    if style not in BUTTON_STYLES:
        style = "primary"
    return Button(label=label, url=url, style=style)


def render_template(
    template: Any,
    msg: IncomingMessage,
    *,
    markdown: bool = False,
    max_length: int = 1000,
) -> list[RenderedMessage]:
    """渲染单个模板 → 可发送消息列表（空列表 = 这条消息没有内容可发）。

    markdown 只在模板 mode=auto 时生效：qq_official 传 True，aiocqhttp 传 False。
    """
    tpl = template if isinstance(template, Template) else Template.from_dict(template)
    mode = tpl.mode if tpl.mode in ("auto", "markdown", "media") else "auto"
    if mode == "media":
        md = False
        out_mode = "media"
    elif mode == "markdown":
        md = True
        out_mode = "markdown"
    else:
        md = bool(markdown)
        out_mode = "markdown" if md else "plain"

    ctx = build_context(msg)
    parts: list[dict] = []
    media: list[Media] = []
    buttons: list[Button] = []

    for b in _sorted_blocks(tpl.blocks):
        kind = str(b.get("kind") or derive_kind(b))
        if is_button_kind(kind):
            if out_mode == "media":
                continue
            btn = _button_from_block(b, ctx)
            if btn is None:
                continue
            if out_mode == "markdown":
                buttons.append(btn)
            else:
                parts.append({"inline": False, "y": _num(b.get("y")), "text": f"{btn.label}：{btn.url}"})
            continue
        if kind in MEDIA_KINDS:
            media.extend(_media_from_block(b, ctx, msg))
            continue
        if kind == "gap":
            continue
        if out_mode == "media":
            continue
        s = _text_from_block(b, ctx, md)
        if not s:
            continue
        inline = is_inline_text_kind(kind)
        y = _num(b.get("y"))
        last = parts[-1] if parts else None
        if inline and last and last["inline"] and last["y"] == y:
            last["text"] = last["text"] + " " + s
        else:
            parts.append({"inline": inline, "y": y, "text": s})

    if out_mode == "media":
        return [RenderedMessage(text="", mode="media", media=media, buttons=[])] if media else []

    text = _truncate("\n\n".join(p["text"] for p in parts if p["text"]), max_length)
    if not text.strip() and not media and not buttons:
        return []
    return [RenderedMessage(text=text, mode=out_mode, media=media, buttons=buttons)]

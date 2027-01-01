"""内置排版：消息 → 要发到 QQ 的内容（固定格式，纯逻辑）。

2.0 暂时不提供自定义模板（积木那套已整体移除，等界面阶段重新设计）。
先用一套固定的、开箱即用的格式，预览和实际发送都走这里，保证看到什么就发什么：

    [抖音] 阿明 · 14:32                 ← 私聊
    [抖音群] 福利群 · 小红 · 14:32       ← 群聊
    标题（视频卡 / 图集）
    正文 / 描述
    https://www.douyin.com/video/123     ← 有链接才出现
    语音：https://…                      ← 语音消息只有地址

图片、表情、视频放在 `media` 里，由发送端转成 QQ 消息；名字取不到时显示「未知用户」，
绝不把账号编号当名字显示。
"""

from __future__ import annotations

from datetime import datetime

from .model import IncomingMessage, Media, RenderedMessage

SOURCE_LABEL = "抖音"
GROUP_LABEL = "抖音群"
UNKNOWN_USER = "未知用户"
UNKNOWN_GROUP = "未知群聊"

_MEDIA_TYPES = ("image", "emoji", "video")

__all__ = ["GROUP_LABEL", "SOURCE_LABEL", "UNKNOWN_GROUP", "UNKNOWN_USER", "format_message"]


def _clock(ts: float) -> str:
    try:
        t = datetime.fromtimestamp(ts) if ts else datetime.now()
    except (OSError, OverflowError, ValueError):
        t = datetime.now()
    return t.strftime("%H:%M")


def _headline(msg: IncomingMessage) -> str:
    src = msg.source
    when = _clock(msg.ts)
    if src.kind == "group":
        group = src.chat_name.strip() or UNKNOWN_GROUP
        sender = src.sender_name.strip() or UNKNOWN_USER
        return f"[{GROUP_LABEL}] {group} · {sender} · {when}"
    peer = (src.chat_name or src.sender_name).strip() or UNKNOWN_USER
    return f"[{SOURCE_LABEL}] {peer} · {when}"


def _truncate(text: str, limit: int) -> str:
    if limit and limit > 0 and len(text) > limit:
        return text[: max(0, limit - 1)] + "…"
    return text


def _collect_media(msg: IncomingMessage) -> list[Media]:
    out: list[Media] = []
    seen: set[str] = set()
    for m in msg.media:
        if m.type not in _MEDIA_TYPES or not m.url or m.url in seen:
            continue
        seen.add(m.url)
        out.append(m)
    return out


def format_message(msg: IncomingMessage, *, max_length: int = 1000) -> RenderedMessage | None:
    """把一条消息排成要发出去的内容；没有任何内容可发时返回 None。"""
    lines: list[str] = []
    title = (msg.title or "").strip()
    body = (msg.text or "").strip()
    if title:
        lines.append(title)
    if body and body != title:
        lines.append(body)
    link = (msg.link or "").strip()
    if link:
        lines.append(link)
    for m in msg.media:
        if m.type == "voice" and m.url:
            lines.append(f"语音：{m.url}")

    media = _collect_media(msg)
    if not lines and not media:
        return None

    text = _headline(msg)
    if lines:
        text = text + "\n" + "\n".join(lines)
    return RenderedMessage(text=_truncate(text, max_length), media=media)

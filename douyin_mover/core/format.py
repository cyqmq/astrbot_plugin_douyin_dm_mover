"""内置排版：消息 → 要发到 QQ 的内容（使用内置默认模板，纯逻辑）。

内置默认模板等价于 2.0 之前的固定格式，不配模板也能发：

    [抖音] 阿明 · 14:32                 ← 私聊
    [抖音群] 福利群 · 小红 · 14:32       ← 群聊
    标题（视频卡 / 图集）
    正文 / 描述
    https://www.douyin.com/video/123     ← 有链接才出现
    语音：https://…                      ← 语音消息只有地址

模板见 core/templates.py（流式积木 + 占位符）；预览和实际发送都走同一套渲染，
保证看到什么就发什么。图片、表情、视频放在 `media` 里，由发送端转成 QQ 消息；
名字取不到时显示「未知用户」，绝不把账号编号当名字显示。
"""

from __future__ import annotations

from .model import IncomingMessage, RenderedMessage
from .templates import (
    DEFAULT_TEMPLATE_ID,
    GROUP_LABEL,
    SOURCE_LABEL,
    UNKNOWN_GROUP,
    UNKNOWN_USER,
    default_template,
    headline_text,
    render_template,
)

__all__ = [
    "DEFAULT_TEMPLATE_ID",
    "GROUP_LABEL",
    "SOURCE_LABEL",
    "UNKNOWN_GROUP",
    "UNKNOWN_USER",
    "format_message",
]


def format_message(msg: IncomingMessage, *, max_length: int = 1000) -> RenderedMessage | None:
    """把一条消息按内置默认模板排成要发出去的内容；没有任何内容可发时返回 None。"""
    out = render_template(default_template(), msg, max_length=max_length, include_all_media=True)
    if out is None:
        return None
    # 只有一行信息行（来源 · 昵称 · 时间）且没有媒体：等于什么都没收到，不发
    lines = [x for x in out.text.split("\n") if x.strip()]
    if not out.media and lines == [headline_text(msg)]:
        return None
    return out

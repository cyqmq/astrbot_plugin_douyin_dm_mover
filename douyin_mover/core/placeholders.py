"""占位符替换（单遍扫描）：{source} {peer_name} {time} {title} {text} {desc} {link} {image_url} {video_url}

单遍扫描的意义：替换进去的消息正文不会被再次当作占位符解析。
例如用户正文里写了「{link}」，最终显示的就是「{link}」原文，不会被替换成链接。
未知占位符原样保留（不报错、不丢内容）。
"""

from __future__ import annotations

import re

PLACEHOLDER_KEYS = ("source", "peer_name", "time", "title", "text", "desc", "link", "image_url", "video_url")
_PLACEHOLDER_RE = re.compile(r"\{([a-z][a-z0-9_]*)\}")
KNOWN = frozenset(PLACEHOLDER_KEYS)

# 占位符中文说明（界面「可用变量」提示用）
PLACEHOLDER_LABELS = {
    "source": "来源名称（固定「抖音」）",
    "peer_name": "对方昵称（私聊 = 好友；群聊 = 群成员）",
    "time": "消息时间（时:分）",
    "title": "卡片标题",
    "text": "消息正文",
    "desc": "描述（正文优先，没有则用标题）",
    "link": "原链接",
    "image_url": "第一张图片地址",
    "video_url": "第一段视频地址",
}


def fill_placeholders(content: str, ctx: dict[str, str]) -> str:
    """单遍替换已知占位符；未知占位符与上下文里没有的键原样保留。"""
    text = str(content or "")

    def repl(m: re.Match[str]) -> str:
        key = m.group(1)
        if key in ctx and key in KNOWN:
            return str(ctx[key])
        return m.group(0)

    return _PLACEHOLDER_RE.sub(repl, text)


def unknown_placeholders(content: str) -> list[str]:
    """列出文本里出现的未知占位符（去重、保持出现顺序）。"""
    seen: list[str] = []
    for m in _PLACEHOLDER_RE.finditer(str(content or "")):
        key = m.group(1)
        if key not in KNOWN and key not in seen:
            seen.append(key)
    return seen

"""2.0 默认值：默认模板、默认设置、数据文件版本。"""

from __future__ import annotations

import copy

from .model import IncomingMessage, Media, Source, Template

DATA_VERSION = 1
DEFAULT_TEMPLATE_ID = "default"

# 默认模板（线性积木；占位符由渲染器替换）：
#   [抖音] 阿明 · 14:32
#   消息正文 / 卡片描述
#   图片（没有图就跳过）
#   [打开链接] 按钮（没有链接就跳过）
DEFAULT_TEMPLATE_BLOCKS = [
    {
        "id": "b_head",
        "type": "text",
        "kind": "text",
        "label": "[{source}] {peer_name} · {time}",
        "x": 0,
        "y": 0,
    },
    {
        "id": "b_body",
        "type": "text",
        "kind": "text",
        "label": "{text}",
        "x": 0,
        "y": 44,
    },
    {
        "id": "b_image",
        "type": "image",
        "kind": "image",
        "label": "",
        "x": 0,
        "y": 88,
    },
    {
        "id": "b_link",
        "type": "button",
        "kind": "link",
        "label": "打开链接",
        "url": "{link}",
        "style": "primary",
        "x": 0,
        "y": 132,
    },
]


def default_template() -> Template:
    return Template(
        id=DEFAULT_TEMPLATE_ID,
        name="默认模板",
        mode="auto",
        blocks=[copy.deepcopy(b) for b in DEFAULT_TEMPLATE_BLOCKS],
    )


DEFAULT_SETTINGS = {
    # 限速（条 / 分钟；0 = 不限）
    "rate_limit_per_target_per_min": 10,
    "rate_limit_global_per_min": 30,
    # 去重窗口（秒）
    "dedupe_window_seconds": 86400,
    # 失败重试：次数 + 退避间隔（秒）
    "retry_max_attempts": 3,
    "retry_backoff_seconds": [5, 30, 120],
    # 断线补拉（只记录不转发）
    "recovery_enabled": True,
    "recovery_conversations": 50,
    "recovery_messages": 50,
    # 内容
    "max_message_length": 1000,
    "max_media_per_batch": 9,
    # 运行
    "log_level": "INFO",
    # 告警：AstrBot 会话标识（UMO），留空 = 不发告警
    "alert_target": "",
    # 默认模板（目标没有指定模板时使用）
    "default_template_id": DEFAULT_TEMPLATE_ID,
}


def default_settings() -> dict:
    return copy.deepcopy(DEFAULT_SETTINGS)


SAMPLE_TIME = 1767250320  # 固定示例时间，预览不随当前时间跳动
SAMPLE_IMAGE = "https://example.com/cover.jpg"
SAMPLE_LINK = "https://www.douyin.com/video/123456"


def sample_message() -> IncomingMessage:
    """预览用示例消息（模板预览接口用）。"""
    return IncomingMessage(
        id="sample:1",
        source=Source(kind="private", chat_id="sample_user", chat_name="阿明"),
        kind="text",
        text="你好，这个视频链接还在吗？",
        title="示例标题",
        link=SAMPLE_LINK,
        media=[Media(type="image", url=SAMPLE_IMAGE)],
        ts=SAMPLE_TIME,
    )

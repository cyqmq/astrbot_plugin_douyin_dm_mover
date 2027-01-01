"""DashboardApi：向 AstrBot WebUI 注册插件可视化 API（façade）。

视图（views/status/index.html）通过 bridge SDK 调用这些接口：
- status：连接状态/配置摘要
- senders：最近给 bot 发过消息的人
- records：最近搬运记录
- qrcode：当前登录二维码（PNG data URL）
- qrcode/refresh：触发刷新登录二维码（后台任务，不阻塞请求）
- login / logout / records/clear

结构：实现已按领域拆分到 ``dyf_core.dashboard_parts``：
- helpers.py：模块级纯函数与常量
- core.py：CoreMixin（生命周期、注册、状态/日志/记录/二维码）
- config.py：ConfigMixin（配置读取/保存/诊断）
- templates.py：TemplatesMixin（模板、渲染预览、草稿、发布）
- account.py：AccountMixin（登录、MFA、档案、好友、关注、Cookie 导入、源群）
- targets.py：TargetsMixin（UMO、平台实例、目标群列表）

本模块保留原有导入路径与全部模块级名字（公开与下划线开头）。
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import time

import qrcode
from astrbot.api import logger

from dyf_core.dashboard_parts.account import AccountMixin
from dyf_core.dashboard_parts.config import ConfigMixin
from dyf_core.dashboard_parts.core import CoreMixin
from dyf_core.dashboard_parts.helpers import (
    _ALLOWED_PLACEHOLDERS,
    _PLACEHOLDER_RE,
    _bad_placeholders,
    _block_order_key,
    _is_flat_block,
    _is_flat_template,
    _is_video_block,
    _persist_templates_checked,
    _qr_data_url,
    _route_diff,
    _targets_of,
    validate_layout,
)
from dyf_core.dashboard_parts.targets import TargetsMixin
from dyf_core.dashboard_parts.templates import TemplatesMixin
from dyf_core.logs import LogRing
from dyf_core.model import validate_block


class DashboardApi(
    CoreMixin, ConfigMixin, TemplatesMixin, AccountMixin, TargetsMixin
):
    pass


__all__ = [
    "_ALLOWED_PLACEHOLDERS",
    "_PLACEHOLDER_RE",
    "AccountMixin",
    "ConfigMixin",
    "CoreMixin",
    "DashboardApi",
    "LogRing",
    "TargetsMixin",
    "TemplatesMixin",
    "_bad_placeholders",
    "_block_order_key",
    "_is_flat_block",
    "_is_flat_template",
    "_is_video_block",
    "_persist_templates_checked",
    "_qr_data_url",
    "_route_diff",
    "_targets_of",
    "asyncio",
    "base64",
    "io",
    "json",
    "logger",
    "os",
    "qrcode",
    "re",
    "time",
    "validate_block",
    "validate_layout",
]

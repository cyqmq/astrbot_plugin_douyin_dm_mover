"""界面本地预览服务器（假数据，不启动 AstrBot 也能看界面）。

用法（仓库根目录）：
    python ui/mock/server.py            # 先 npm run build 生成 views/status/
    python ui/mock/server.py --port 8765
    python ui/mock/server.py --port 8766 --empty

它做三件事：
1. 把 views/status/ 的打包产物当静态页面提供（地址就是 http://127.0.0.1:8765/）；
2. 在 /api/plugin/page/bridge-sdk.js 提供一份「页面桥替身」，实现与 AstrBot 页面桥相同的
   apiGet / apiPost（页面代码不用区分是在 AstrBot 里还是在本地预览）；
3. 在 /api/mock/<接口路径> 提供假数据接口，字段与 docs/API-v2.md 完全一致，全部存在内存里，
   刷新页面就恢复初始状态，不会真的发任何 QQ / 抖音消息。
   模板校验 / 预览直接调用仓库里的 douyin_mover.core.templates（和真实后端同一套逻辑）。
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import struct
import sys
import threading
import time
import uuid
import zlib
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATIC = ROOT / "views" / "status"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
try:  # 仓库里的模板核心（纯逻辑，不依赖 AstrBot）；拿不到时退回简单实现
    from douyin_mover.core import templates as tpl_core
except Exception:  # 预览服务不因导入失败而启动不了
    tpl_core = None

BRIDGE_JS = r"""(function () {
  const preview = { __preview: true, __previewMode: '__PREVIEW_MODE__' };
  async function call(method, endpoint, params, body) {
    const ep = String(endpoint || '').replace(/^\/+/, '');
    if (!ep || ep.includes('?') || ep.includes('#')) throw new Error('接口路径不对');
    const url = new URL('/api/mock/' + ep, window.location.origin);
    if (method === 'GET' && params) {
      for (const k of Object.keys(params)) {
        const v = params[k];
        if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, String(v));
      }
    }
    const init = method === 'POST'
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }
      : { method: 'GET' };
    const res = await fetch(url, init);
    if (!res.ok) throw new Error('请求失败（' + res.status + '）');
    return await res.json();
  }
  const themeOf = () => document.documentElement.getAttribute('data-theme') || 'light';
  const bridge = {
    ...preview,
    apiGet: (ep, params) => call('GET', ep, params),
    apiPost: (ep, body) => call('POST', ep, null, body),
    ready: async () => ({ pluginName: 'douyin_dm_mover', pageName: 'status', isDark: themeOf() === 'dark' }),
    getContext: () => ({ pluginName: 'douyin_dm_mover', pageName: 'status', isDark: themeOf() === 'dark' }),
    onContext: () => () => {},
    toggleTheme() {
      const next = themeOf() === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      return next;
    },
  };
  window.AstrBotPluginView = bridge;
  window.AstrBotPluginPage = bridge;
})();
"""

PLATFORMS = [
    {"id": "aiocqhttp", "name": "NapCat", "type": "aiocqhttp"},
    {"id": "qq_official", "name": "QQ 官方机器人", "type": "qq_official"},
]
PLATFORM_NAMES = {"aiocqhttp": "NapCat", "qq_official": "QQ 官方机器人", "telegram": "Telegram"}

METRIC_DEFINITIONS = {
    "received": "实时收到的消息（不含断线补回）；收到 = 已跳过 + 已送达 + 部分成功 + 发送失败 + 媒体下载失败",
    "matched": "命中规则并生成发送任务的消息（= 收到 − 已跳过）",
    "forwarded": "所有目标都发送成功的消息",
    "partial": "部分目标成功、部分失败的消息",
    "failed": "所有目标都发送失败的消息（已忽略的也算在内；只统计当天新失败的，之前还没处理的「已放弃」在首页待处理里单独列出，不计入今日失败；媒体下载失败、登录失效等问题不算在这里，见首页「待处理事项」）",
    "media_failed": "媒体下载失败、没能发送的消息（单列，不算在「发送失败」里；处理进度见首页「待处理事项」，记录里可按「媒体失败」筛选）",
    "ignored": "已忽略的发送失败（仍算失败，不再提醒）",
    "abandoned": "此刻还没处理的「已放弃」发送失败（含今天以前失败的；在首页待处理里单独列出，不计入今日「发送失败」，这是此刻数量，不是今日累计）",
    "recovered": "断线补回的消息，只记录不转发（不计入收到）",
    "skipped": "未转发并跳过的消息（重复 + 没有规则命中 + 没有可发送内容）",
    "skipped_duplicate": "重复消息，已跳过",
    "skipped_no_rule": "没有规则命中，已跳过",
    "skipped_empty": "没有可发送的内容，已跳过",
    "retrying": "正在排队 / 等待自动重试的发送任务（此刻数量，不是今日累计）",
}

DEFAULT_BLOCKS = [
    {"id": "b_info", "type": "info"},
    {"id": "b_title", "type": "title", "text": "${title}"},
    {"id": "b_desc", "type": "desc", "text": "${desc}"},
    {"id": "b_link", "type": "link", "text": "${link}"},
    {"id": "b_voice", "type": "voice"},
]

PRESETS_FALLBACK = [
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
        "name": "视频卡片（封面+链接）",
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

PLACEHOLDERS_FALLBACK = [
    {"name": "source", "label": "来源平台（抖音）"},
    {"name": "time", "label": "消息时间（时:分）"},
    {"name": "nickname", "label": "发送者昵称"},
    {"name": "group", "label": "群名（私聊为空）"},
    {"name": "title", "label": "标题（视频卡 / 图集才有）"},
    {"name": "desc", "label": "正文 / 描述"},
    {"name": "body", "label": "正文原文"},
    {"name": "link", "label": "链接"},
    {"name": "image", "label": "图片地址"},
    {"name": "video", "label": "视频地址"},
    {"name": "voice", "label": "语音地址"},
]

DEFAULT_SETTINGS = {
    "rate_limit_per_target_per_min": 10,
    "rate_limit_global_per_min": 30,
    "dedupe_window_seconds": 86400,
    "retry_max_attempts": 4,
    "retry_backoff_seconds": [5, 30, 120],
    "recovery_enabled": True,
    "recovery_conversations": 50,
    "recovery_messages": 50,
    "max_message_length": 1000,
    "max_media_per_batch": 9,
    "log_level": "INFO",
    "alert_target": "",
}


# ----------------------------------------------------------------------
# 假数据
# ----------------------------------------------------------------------
def _now() -> float:
    return time.time()


def _day_key(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _zero_metrics() -> dict:
    return {
        "received": 0,
        "matched": 0,
        "forwarded": 0,
        "partial": 0,
        "failed": 0,
        "media_failed": 0,
        "ignored": 0,
        "abandoned": 0,
        "recovered": 0,
        "skipped": 0,
        "skipped_duplicate": 0,
        "skipped_no_rule": 0,
        "skipped_empty": 0,
        "retrying": 0,
    }


def _presets() -> list:
    if tpl_core is not None:
        return copy.deepcopy(tpl_core.PRESETS)
    return copy.deepcopy(PRESETS_FALLBACK)


def _placeholders() -> list:
    if tpl_core is not None:
        return [{"name": k, "label": v} for k, v in tpl_core.PLACEHOLDERS.items()]
    return copy.deepcopy(PLACEHOLDERS_FALLBACK)


def _default_template_dict() -> dict:
    if tpl_core is not None:
        d = tpl_core.default_template().to_dict()
        return d
    return {
        "id": "tpl_default",
        "name": "默认模板",
        "blocks": copy.deepcopy(DEFAULT_BLOCKS),
        "builtin": True,
        "preset": "",
        "created_at": 0.0,
        "updated_at": 0.0,
    }


def _template_from_preset(preset_id: str, name: str, tid: str, now: float) -> dict | None:
    if tpl_core is not None:
        tpl = tpl_core.template_from_preset(preset_id, name=name, tid=tid)
        if tpl is None:
            return None
        d = tpl.to_dict()
        d["created_at"] = now - 86400
        d["updated_at"] = now - 3600
        return d
    preset = next((p for p in PRESETS_FALLBACK if p["id"] == preset_id), None)
    if preset is None:
        return None
    return {
        "id": tid,
        "name": name or preset["name"],
        "blocks": copy.deepcopy(preset["blocks"]),
        "builtin": False,
        "preset": preset_id,
        "created_at": now - 86400,
        "updated_at": now - 3600,
    }


def _preview_sample(data) -> object:
    """预览用示例消息（和真实后端 service._sample_from 的覆盖项一致）；拿不到模板核心时返回 None。"""
    if tpl_core is None:
        return None
    base = tpl_core.sample_message()
    if not isinstance(data, dict) or not data:
        return base
    try:
        from douyin_mover.core.model import IncomingMessage, Source
    except Exception:
        return base
    kind = str(data.get("source_kind") or data.get("kind") or "private")
    if kind == "group":
        group = str(data.get("group") or "示例群聊")
        nickname = str(data.get("nickname") or "小红")
        source = Source(kind="group", chat_id="sample_g", chat_name=group, sender_id="sample_u2", sender_name=nickname)
    else:
        nickname = str(data.get("nickname") or "阿明")
        source = Source(kind="private", chat_id="sample_u", chat_name=nickname)
    return IncomingMessage(
        id=base.id,
        source=source,
        kind=str(data.get("message_kind") or base.kind),
        text=str(data.get("desc") if data.get("desc") is not None else data.get("text", base.text)),
        title=str(data.get("title") if data.get("title") is not None else base.title),
        link=str(data.get("link") if data.get("link") is not None else base.link),
        media=list(base.media),
        ts=base.ts,
    )


def _channels(now: float, sent: int, failed: int, last_success: float, last_error: str = "") -> list:
    return [
        {
            "adapter_id": "aiocqhttp",
            "name": "NapCat",
            "type": "aiocqhttp",
            "available": True,
            "official": False,
            "last_success_at": last_success,
            "last_error": last_error if failed else "",
            "last_error_at": (now - 260) if (failed and last_error) else 0.0,
            "sent": sent,
            "failed": failed,
        },
        {
            "adapter_id": "qq_official",
            "name": "QQ 官方机器人",
            "type": "qq_official",
            "available": True,
            "official": True,
            "last_success_at": 0.0,
            "last_error": "",
            "last_error_at": 0.0,
            "sent": 0,
            "failed": 0,
        },
    ]


def _qr_png_base64() -> str:
    """画一张假二维码 PNG（25x25，带三个定位角），纯标准库。"""
    n = 25
    grid = [[0] * n for _ in range(n)]
    for r in range(n):
        for c in range(n):
            grid[r][c] = 1 if ((r * 7 + c * 13 + (r ^ c) * 3) % 5) < 2 else 0

    def finder(r0: int, c0: int) -> None:
        for r in range(7):
            for c in range(7):
                edge = r in (0, 6) or c in (0, 6)
                core = 2 <= r <= 4 and 2 <= c <= 4
                grid[r0 + r][c0 + c] = 1 if (edge or core) else 0

    finder(0, 0)
    finder(0, n - 7)
    finder(n - 7, 0)
    scale = 6
    size = n * scale + 2 * 4 * scale
    rows = []
    for y in range(size):
        row = bytearray([0])  # 每行开头是过滤类型：0 = 不滤波
        for x in range(size):
            r = (y - 4 * scale) // scale
            c = (x - 4 * scale) // scale
            dark = 0 <= r < n and 0 <= c < n and grid[r][c] == 1
            row.extend((0, 0, 0) if dark else (255, 255, 255))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    return base64.b64encode(png).decode("ascii")


def _initial_targets(now: float) -> list:
    return [
        {
            "id": "tgt_893a2ba217",
            "adapter": "aiocqhttp",
            "kind": "group",
            "value": "987654321",
            "display_name": "福利群",
            "remark": "主群",
            "enabled": True,
            "draft": False,
            "default_template_id": "",
            "last_test_at": now - 3600,
            "last_test_ok": True,
        },
        {
            "id": "tgt_d80d7ff70f",
            "adapter": "aiocqhttp",
            "kind": "group",
            "value": "123456789",
            "display_name": "通知群",
            "remark": "",
            "enabled": True,
            "draft": False,
            "default_template_id": "",
            "last_test_at": now - 260,
            "last_test_ok": False,
        },
        {
            "id": "tgt_5c1d2e3f4a",
            "adapter": "qq_official",
            "kind": "group",
            "value": "556677",
            "display_name": "官方测试群",
            "remark": "QQ 官方机器人只能发群聊",
            "enabled": True,
            "draft": False,
            "default_template_id": "",
            "last_test_at": 0.0,
            "last_test_ok": None,
        },
        {
            "id": "tgt_draft01",
            "adapter": "aiocqhttp",
            "kind": "group",
            "value": "",
            "display_name": "还没定的小群",
            "remark": "",
            "enabled": True,
            "draft": True,
            "default_template_id": "",
            "last_test_at": 0.0,
            "last_test_ok": None,
        },
        {
            "id": "tgt_old_test",
            "adapter": "aiocqhttp",
            "kind": "group",
            "value": "111222333",
            "display_name": "旧测试群",
            "remark": "",
            "enabled": True,
            "draft": False,
            "default_template_id": "",
            "last_test_at": 0.0,
            "last_test_ok": None,
        },
        {
            "id": "tgt_old01",
            "adapter": "telegram",
            "kind": "group",
            "value": "10086",
            "display_name": "旧 Telegram 群",
            "remark": "",
            "enabled": True,
            "draft": False,
            "default_template_id": "",
            "last_test_at": 0.0,
            "last_test_ok": None,
        },
    ]


def empty_state() -> dict:
    """空数据：刚装好插件、还没登录抖音、没有规则的样子（界面上全是真实文案和空状态）。"""
    return {
        "platforms": copy.deepcopy(PLATFORMS),
        "account": {
            "state": "stopped",
            "nickname": "",
            "avatar": "",
            "last_error": "",
            "mfa_waiting": False,
            "mfa_mobile": "",
            "online_at": 0.0,
        },
        "receiver": {
            "connected_at": 0.0,
            "last_message_at": 0.0,
            "messages": 0,
            "duplicates": 0,
            "errors": 0,
            "reconnects": 0,
        },
        "queue": {"pending": 0, "failed": 0, "ignored": 0, "retrying": 0},
        "counters": {"received": 0, "forwarded": 0, "failed": 0, "recovered": 0},
        "metrics": {"today": _zero_metrics(), "total": _zero_metrics()},
        "channels": _channels(0.0, 0, 0, 0.0),
        "targets": [],
        "templates": [_default_template_dict()],
        "rules": [],
        "settings": copy.deepcopy(DEFAULT_SETTINGS),
        "pending": [],
        "friends": [],
        "groups": [],
        "events": [],
        "logs": [],
        "qr": None,
        "qr_made_at": 0.0,
    }


def initial_state() -> dict:
    now = _now()
    # 口径：收到 = 已跳过 + 已送达 + 部分成功 + 发送失败 + 媒体下载失败
    # 今日 12 = 2 + 8 + 0 + 1 + 1；总计 342 = 41 + 295 + 2 + 3 + 1（严格算平）
    today = {
        "received": 12,
        "matched": 10,
        "forwarded": 8,
        "partial": 0,
        "failed": 1,
        "media_failed": 1,
        "ignored": 0,
        "recovered": 3,
        "skipped": 2,
        "skipped_duplicate": 1,
        "skipped_no_rule": 1,
        "skipped_empty": 0,
        "retrying": 1,
    }
    total = {
        "received": 342,
        "matched": 301,
        "forwarded": 295,
        "partial": 2,
        "failed": 3,
        "media_failed": 1,
        "ignored": 1,
        "recovered": 12,
        "skipped": 41,
        "skipped_duplicate": 5,
        "skipped_no_rule": 34,
        "skipped_empty": 2,
        "retrying": 1,
    }
    templates = [_default_template_dict()]
    for tid, preset_id, name in (
        ("tpl_video", "video_card", "视频卡片（封面+链接）"),
        ("tpl_group", "group_card", "群消息卡"),
    ):
        tpl = _template_from_preset(preset_id, name, tid, now)
        if tpl is not None:
            templates.append(tpl)
    return {
        "platforms": copy.deepcopy(PLATFORMS),
        "account": {
            "state": "online",
            "nickname": "搬运小号",
            "avatar": "",
            "last_error": "",
            "mfa_waiting": False,
            "mfa_mobile": "",
            "online_at": 0.0,
        },
        "receiver": {
            "connected_at": now - 3600 * 3,
            "last_message_at": now - 42,
            "messages": 342,
            "duplicates": 5,
            "errors": 0,
            "reconnects": 1,
        },
        "queue": {"pending": 0, "failed": 2, "ignored": 1, "retrying": 1},
        "counters": {"received": 342, "forwarded": 300, "failed": 3, "recovered": 12},
        "metrics": {"today": today, "total": total},
        "channels": _channels(now, 300, 3, now - 42, "对方群还没有拉机器人进群"),
        "targets": _initial_targets(now),
        "templates": templates,
        "rules": [
            {
                "id": "r1",
                "name": "阿明的私信 → 福利群",
                "enabled": True,
                "fallback": False,
                "match": {
                    "sources": [{"kind": "private", "id": "1001"}],
                    "types": ["video_card", "text"],
                    "keywords_include": [],
                    "keywords_exclude": [],
                },
                "targets": [{"target_id": "tgt_893a2ba217", "template_id": "tpl_video"}],
            },
            {
                "id": "r2",
                "name": "抖音福利群 → 官方测试群",
                "enabled": True,
                "fallback": False,
                "match": {
                    "sources": [{"kind": "group", "id": "2001"}],
                    "types": [],
                    "keywords_include": [],
                    "keywords_exclude": [],
                },
                "targets": [{"target_id": "tgt_5c1d2e3f4a", "template_id": "tpl_group"}],
            },
            {
                "id": "r3",
                "name": "其它消息兜底",
                "enabled": True,
                "fallback": True,
                "match": {"sources": [], "types": [], "keywords_include": [], "keywords_exclude": []},
                "targets": [{"target_id": "tgt_d80d7ff70f", "template_id": ""}],
            },
        ],
        "settings": copy.deepcopy(DEFAULT_SETTINGS),
        "pending": [
            {
                "id": "job:job_abc",
                "job_id": "job_abc",
                "type": "send_failed",
                "type_text": "发送失败",
                "status": "failed",
                "status_text": "已放弃",
                "summary": "发送到 通知群 失败：对方群还没有拉机器人进群",
                "message_id": "m-6",
                "route_id": "r3",
                "target": "aiocqhttp:group:123456789",
                "target_text": "通知群",
                "error": "对方群还没有拉机器人进群",
                "attempts": 4,
                "failure_kind": "retryable",
                "retryable": True,
                "ignorable": True,
                "next_retry_at": 0.0,
                "created_at": now - 260,
                "updated_at": now - 260,
                "actions": ["retry", "ignore"],
                "detail": {
                    "job_id": "job_abc",
                    "message_id": "m-6",
                    "route_id": "r3",
                    "target": "aiocqhttp:group:123456789",
                    "error": "对方群还没有拉机器人进群",
                    "attempts": 4,
                    "failure_kind": "retryable",
                },
            },
            {
                "id": "job:job_xyz",
                "job_id": "job_xyz",
                "type": "send_failed",
                "type_text": "发送失败",
                "status": "retrying",
                "status_text": "正在自动重试",
                "summary": "发送到 福利群 失败：NapCat 暂时没有响应",
                "message_id": "m-9",
                "route_id": "r1",
                "target": "aiocqhttp:group:987654321",
                "target_text": "福利群",
                "error": "NapCat 暂时没有响应",
                "attempts": 1,
                "failure_kind": "uncertain",
                "retryable": False,
                "ignorable": True,
                "next_retry_at": now + 14,
                "created_at": now - 20,
                "updated_at": now - 20,
                "actions": [],
                "detail": {
                    "job_id": "job_xyz",
                    "message_id": "m-9",
                    "route_id": "r1",
                    "target": "aiocqhttp:group:987654321",
                    "error": "NapCat 暂时没有响应",
                    "attempts": 1,
                    "failure_kind": "uncertain",
                },
            },
            {
                "id": "issue:p1",
                "type": "media_download_failed",
                "type_text": "媒体下载失败",
                "status": "open",
                "status_text": "待处理",
                "summary": "阿明 的图片消息里有一张图片下载失败：链接已过期",
                "target": "aiocqhttp:group:987654321",
                "target_text": "福利群",
                "detail": {
                    "message_id": "m-10",
                    "url": "https://example.invalid/a.jpg",
                    "job_id": "job_media",
                    "target": "aiocqhttp:group:987654321",
                    "media_index": 1,
                    "error": "链接已过期",
                    "source": {"kind": "private", "chat_id": "1001", "chat_name": "阿明", "sender_name": "阿明"},
                },
                "retryable": True,
                "ignorable": True,
                "next_retry_at": 0.0,
                "created_at": now - 600,
                "updated_at": now - 600,
                "actions": ["retry", "ignore"],
            },
        ],
        # 已被忽略、还能「撤销忽略」的任务（与事件里的 job_old 对应）
        "ignored_jobs": [
            {
                "id": "job:job_old",
                "job_id": "job_old",
                "type": "send_failed",
                "type_text": "发送失败",
                "status": "ignored",
                "status_text": "已忽略",
                "summary": "发送到 旧测试群 失败：对方群不存在",
                "message_id": "m-3",
                "route_id": "r1",
                "target": "aiocqhttp:group:111222333",
                "target_text": "旧测试群",
                "error": "对方群不存在",
                "attempts": 4,
                "failure_kind": "non_retryable",
                "retryable": False,
                "ignorable": False,
                "next_retry_at": 0.0,
                "created_at": now - 1400,
                "updated_at": now - 1400,
                "actions": [],
                "detail": {
                    "job_id": "job_old",
                    "message_id": "m-3",
                    "route_id": "r1",
                    "target": "aiocqhttp:group:111222333",
                    "error": "对方群不存在",
                },
            },
        ],
        "friends": [
            {"uid": "1001", "nickname": "阿明", "remark_name": "阿明（客户）"},
            {"uid": "1002", "nickname": "小鹿", "remark_name": ""},
            {"uid": "1003", "nickname": "老王", "remark_name": ""},
        ],
        "groups": [
            {
                "group_id": "2001",
                "name": "抖音福利群",
                "member_count": 3,
                "members": [
                    {"uid": "1001", "nickname": "阿明", "role": 1},
                    {"uid": "1002", "nickname": "小鹿", "role": 0},
                    {"uid": "1003", "nickname": "老王", "role": 0},
                ],
            },
            {
                "group_id": "2002",
                "name": "内部测试群",
                "member_count": 2,
                "members": [
                    {"uid": "1001", "nickname": "阿明", "role": 1},
                    {"uid": "1002", "nickname": "小鹿", "role": 0},
                ],
            },
        ],
        "events": [
            {
                "ts": now - 42,
                "kind": "forwarded",
                "kind_text": "已送达",
                "ok": True,
                "summary": "消息已发到 福利群",
                "detail": {"message_id": "m-7", "route_id": "r1", "target": "aiocqhttp:group:987654321", "attempts": 1},
            },
            {
                "ts": now - 42,
                "kind": "received",
                "kind_text": "收到消息",
                "ok": True,
                "summary": "收到 阿明 的 视频卡片，已加入发送队列（1 个目标）",
                "detail": {
                    "message_id": "m-7",
                    "kind": "video_card",
                    "source": {"kind": "private", "chat_id": "1001", "chat_name": "阿明", "sender_name": "阿明"},
                    "routes": ["r1"],
                    "targets": ["aiocqhttp:group:987654321"],
                    "jobs": 1,
                },
            },
            {
                "ts": now - 260,
                "kind": "failed",
                "kind_text": "发送失败",
                "ok": False,
                "summary": "发送失败（通知群）：对方群还没有拉机器人进群",
                "detail": {
                    "message_id": "m-6",
                    "route_id": "r3",
                    "target": "aiocqhttp:group:123456789",
                    "attempts": 4,
                    "error": "对方群还没有拉机器人进群",
                    "failure_kind": "retryable",
                },
            },
            {
                "ts": now - 600,
                "kind": "media_failed",
                "kind_text": "媒体下载失败",
                "ok": False,
                "summary": "媒体下载失败（福利群）：阿明 的图片消息里有一张图片下载失败：链接已过期",
                "detail": {
                    "issue_id": "issue:p1",
                    "type": "media_download_failed",
                    "summary": "阿明 的图片消息里有一张图片下载失败：链接已过期",
                    "message_id": "m-10",
                    "target": "aiocqhttp:group:987654321",
                    "url": "https://example.invalid/a.jpg",
                    "media_index": 1,
                    "error": "链接已过期",
                    "source": {"kind": "private", "chat_id": "1001", "chat_name": "阿明", "sender_name": "阿明"},
                    "job_id": "job_media",
                },
            },
            {
                "ts": now - 900,
                "kind": "skipped",
                "kind_text": "已跳过",
                "ok": True,
                "summary": "收到 小鹿 的 文本，没有规则命中，已跳过",
                "detail": {
                    "message_id": "m-5",
                    "kind": "text",
                    "source": {"kind": "private", "chat_id": "1002", "chat_name": "小鹿", "sender_name": "小鹿"},
                    "reason": "no_rule",
                    "reason_text": "没有规则命中",
                },
            },
            {
                "ts": now - 1200,
                "kind": "skipped",
                "kind_text": "已跳过",
                "ok": True,
                "summary": "收到 阿明 的 图片，重复消息，已跳过",
                "detail": {
                    "message_id": "m-4",
                    "kind": "image",
                    "source": {"kind": "private", "chat_id": "1001", "chat_name": "阿明", "sender_name": "阿明"},
                    "reason": "duplicate",
                    "reason_text": "重复消息",
                },
            },
            {
                "ts": now - 1400,
                "kind": "ignored",
                "kind_text": "已忽略",
                "ok": True,
                "summary": "已忽略发送失败（旧测试群）：对方群不存在",
                "detail": {
                    "job_id": "job_old",
                    "message_id": "m-3",
                    "route_id": "r1",
                    "target": "aiocqhttp:group:111222333",
                    "error": "对方群不存在",
                },
            },
            {
                "ts": now - 1500,
                "kind": "failed",
                "kind_text": "发送失败",
                "ok": False,
                "summary": "发送失败（福利群）：NapCat 暂时没有响应",
                "detail": {
                    "message_id": "m-9",
                    "route_id": "r1",
                    "target": "aiocqhttp:group:987654321",
                    "attempts": 1,
                    "error": "NapCat 暂时没有响应",
                    "failure_kind": "uncertain",
                },
            },
            {
                "ts": now - 3600,
                "kind": "recovered",
                "kind_text": "断线补回",
                "ok": True,
                "summary": "连接断开后重连，离线约 2 分 10 秒，补回 3 条消息（1 个会话），只记录不转发",
                "detail": {
                    "reason": "disconnect",
                    "reason_text": "连接断开后重连",
                    "gap_seconds": 130,
                    "conversations": 1,
                    "recovered": 3,
                    "ok": True,
                    "note": "",
                    "conversations_detail": [{"chat_id": "1001", "chat_name": "阿明", "kind": "private", "count": 3}],
                },
            },
            {
                "ts": now - 7200,
                "kind": "state",
                "kind_text": "状态变化",
                "ok": True,
                "summary": "抖音账号「搬运小号」：在线",
                "detail": {"state": "online", "state_text": "在线", "nickname": "搬运小号", "last_error": ""},
            },
        ],
        "logs": [
            {"ts": now - 42, "level": "INFO", "msg": "收到私信消息 m-7，命中规则「阿明的私信 → 福利群」，已加入发送队列"},
            {"ts": now - 42, "level": "INFO", "msg": "消息 m-7 已发到 福利群"},
            {"ts": now - 260, "level": "WARNING", "msg": "发送失败（通知群）：对方群还没有拉机器人进群，准备第 2 次重试"},
            {"ts": now - 270, "level": "WARNING", "msg": "发送失败（通知群）：对方群还没有拉机器人进群，准备第 3 次重试"},
            {"ts": now - 280, "level": "WARNING", "msg": "发送失败（通知群）：对方群还没有拉机器人进群，准备第 4 次重试"},
            {"ts": now - 290, "level": "ERROR", "msg": "消息 m-6 重试 3 次仍未发出，已标记为发送失败"},
            {"ts": now - 3600, "level": "WARNING", "msg": "与抖音的连接断开，正在重新连接"},
            {"ts": now - 3590, "level": "INFO", "msg": "已重新连接抖音，开始补拉离线期间的消息（只记录，不转发）"},
            {"ts": now - 3590, "level": "INFO", "msg": "补拉完成：补回 3 条消息（1 个会话）"},
            {"ts": now - 7200, "level": "INFO", "msg": "抖音账号「搬运小号」已上线，开始接收私信"},
        ],
        "qr": None,
        "qr_made_at": 0.0,
    }


# ----------------------------------------------------------------------
# 假接口
# ----------------------------------------------------------------------
class MockState:
    def __init__(self, empty: bool = False) -> None:
        self.lock = threading.Lock()
        self.empty = bool(empty)
        self.state = empty_state() if empty else initial_state()
        self.qr_png = _qr_png_base64()

    # ---- 状态 ----
    def _platform_ids(self) -> list:
        return [p["id"] for p in self.state["platforms"]]

    def _platform_types(self) -> dict:
        return {p["id"]: p.get("type", "") for p in self.state["platforms"]}

    def _target_dict(self, res: dict) -> dict:
        d = copy.deepcopy(res)
        draft = bool(d.get("draft")) or not str(d.get("value") or "").strip()
        d["draft"] = draft
        adapter = str(d.get("adapter") or "")
        pt = self._platform_types()
        d["adapter_mismatch"] = adapter not in pt
        d["adapter_name"] = PLATFORM_NAMES.get(adapter, adapter)
        d["adapter_type"] = pt.get(adapter, "")
        d["in_use"] = sum(
            1
            for r in self.state["rules"]
            for t in (r.get("targets") or [])
            if isinstance(t, dict) and t.get("target_id") == d.get("id")
        )
        if draft:
            d["label"] = d.get("display_name") or "未命名目标"
        else:
            kind = "群" if d.get("kind") == "group" else "私聊"
            d["label"] = d.get("display_name") or f"{d['adapter_name']} {kind} {d.get('value', '')}"
        return d

    def _metrics_snapshot(self) -> dict:
        now = _now()
        today = dict(self.state["metrics"]["today"])
        total = dict(self.state["metrics"]["total"])
        retrying = int(self.state["queue"].get("retrying", 0))
        today["retrying"] = retrying
        total["retrying"] = retrying
        # 已放弃、还没处理（未忽略）的发送失败：此刻数量（可能不是今天失败的，不计入今日「发送失败」）
        abandoned = sum(
            1
            for it in self.state["pending"]
            if it.get("type") == "send_failed" and it.get("status") == "failed"
        )
        for d in (today, total):
            d["skipped"] = d.get("skipped_duplicate", 0) + d.get("skipped_no_rule", 0) + d.get("skipped_empty", 0)
            d["matched"] = max(0, int(d.get("received", 0)) - int(d.get("skipped", 0)))
            d["abandoned"] = abandoned
        return {"day": _day_key(now), "today": today, "total": total, "definitions": dict(METRIC_DEFINITIONS)}

    def _worker_running(self) -> bool:
        return self.state["account"]["state"] in ("online", "reconnecting")

    def _tick(self) -> None:
        """预览用的小把戏：扫码 4 秒后自动「登录成功」；重试中的任务到时间后自动「发送成功」。"""
        now = _now()
        acct = self.state["account"]
        if acct["state"] == "logging_in" and acct.get("online_at") and now >= acct["online_at"]:
            acct["state"] = "online"
            acct["nickname"] = acct["nickname"] or "搬运小号"
            acct["last_error"] = ""
            acct["mfa_waiting"] = False
            acct["online_at"] = 0.0
            self.state["qr"] = None
            self.state["receiver"]["connected_at"] = now
            self.state["events"].insert(
                0,
                {
                    "ts": now,
                    "kind": "state",
                    "kind_text": "状态变化",
                    "ok": True,
                    "summary": "抖音账号「搬运小号」：在线",
                    "detail": {"state": "online", "state_text": "在线", "nickname": "搬运小号", "last_error": ""},
                },
            )
            self.state["logs"].insert(0, {"ts": now, "level": "INFO", "msg": "扫码登录成功，开始接收私信"})
        for item in list(self.state["pending"]):
            if item.get("type") != "send_failed" or item.get("status") != "retrying":
                continue
            if float(item.get("next_retry_at") or 0) > now:
                continue
            self.state["pending"].remove(item)
            self.state["queue"]["retrying"] = max(0, int(self.state["queue"].get("retrying", 0)) - 1)
            self.state["queue"]["failed"] = max(0, int(self.state["queue"].get("failed", 0)) - 1)
            today = self.state["metrics"]["today"]
            today["failed"] = max(0, int(today.get("failed", 0)) - 1)
            today["forwarded"] = int(today.get("forwarded", 0)) + 1
            total = self.state["metrics"]["total"]
            total["failed"] = max(0, int(total.get("failed", 0)) - 1)
            total["forwarded"] = int(total.get("forwarded", 0)) + 1
            target = str(item.get("target") or "")
            label = item.get("target_text") or target
            self.state["events"].insert(
                0,
                {
                    "ts": now,
                    "kind": "forwarded",
                    "kind_text": "已送达",
                    "ok": True,
                    "summary": f"消息已发到 {label}（重试成功）",
                    "detail": {
                        "message_id": item.get("message_id", ""),
                        "route_id": item.get("route_id", ""),
                        "target": target,
                        "attempts": int(item.get("attempts", 1)) + 1,
                    },
                },
            )
            self.state["logs"].insert(0, {"ts": now, "level": "INFO", "msg": f"重试成功，消息已发到 {label}"})

    def status(self) -> dict:
        with self.lock:
            self._tick()
            s = self.state
            acct = s["account"]
            texts = {
                "stopped": "未启动",
                "logging_in": "正在登录",
                "online": "在线",
                "reconnecting": "正在重连",
                "needs_login": "需要重新登录",
            }
            recv_texts = {
                "stopped": "未开始接收",
                "connecting": "正在连接",
                "receiving": "接收正常",
                "reconnecting": "正在重连",
                "needs_login": "登录已失效",
            }
            rstate = {
                "online": "receiving",
                "logging_in": "connecting",
                "reconnecting": "reconnecting",
                "needs_login": "needs_login",
            }.get(acct["state"], "stopped")
            recv = dict(s["receiver"])
            recv.update({"state": rstate, "state_text": recv_texts[rstate]})
            now = _now()
            running = self._worker_running()
            last_tick = now - 1 if running else 0.0
            return {
                "ok": True,
                "account": {
                    "state": acct["state"],
                    "state_text": texts.get(acct["state"], acct["state"]),
                    "nickname": acct["nickname"],
                    "avatar": acct.get("avatar", ""),
                    "last_error": acct["last_error"],
                    "mfa_waiting": acct["mfa_waiting"],
                    "mfa_mobile": acct["mfa_mobile"],
                },
                "receiver": recv,
                "queue": dict(s["queue"]),
                "counters": dict(s["counters"]),
                "metrics": self._metrics_snapshot(),
                "channels": copy.deepcopy(s["channels"]),
                "heartbeat": {"ts": now, "last_tick": last_tick, "worker_running": running},
                "pending_count": len(s["pending"]),
            }

    # ---- 账号 ----
    def qrcode(self) -> dict:
        with self.lock:
            s = self.state
            if s["account"]["state"] != "logging_in":
                s["account"]["state"] = "logging_in"
                s["account"]["online_at"] = _now() + 4
                s["qr_made_at"] = _now()
            s["qr"] = {
                "url": "",
                "image_base64": self.qr_png,
                "state": "pending",
                "expires_at": _now() + 180,
                "detail": "请用抖音 App 扫码登录",
            }
            return {"ok": True, "detail": "请用抖音 App 扫码登录", "qr": dict(s["qr"])}

    def login(self, body: dict) -> dict:
        code = str(body.get("code") or "").strip()
        if not code:
            return {"ok": False, "detail": "请输入短信验证码"}
        with self.lock:
            acct = self.state["account"]
            if not acct["mfa_waiting"]:
                return {"ok": False, "detail": "现在不需要验证码，请先获取二维码并扫码登录"}
            acct["mfa_waiting"] = False
            acct["state"] = "online"
            acct["online_at"] = 0.0
            return {"ok": True, "detail": "验证码已提交，请稍等片刻"}

    def logout(self) -> dict:
        with self.lock:
            acct = self.state["account"]
            acct.update({"state": "stopped", "nickname": "", "last_error": "", "mfa_waiting": False, "online_at": 0.0})
            self.state["qr"] = None
            return {"ok": True, "detail": "已退出登录并清除本机登录信息"}

    def reconnect(self) -> dict:
        with self.lock:
            acct = self.state["account"]
            if acct["state"] in ("stopped", "needs_login"):
                return {"ok": False, "detail": "无法重连：当前还没有登录，请先扫码登录"}
            acct["state"] = "online"
            acct["last_error"] = ""
            return {"ok": True, "detail": "已重新连接抖音，正在恢复接收"}

    # ---- 规则 ----
    def save_rules(self, body: dict) -> dict:
        rules = body.get("rules")
        if not isinstance(rules, list):
            return {"ok": False, "detail": "规则没有保存，请检查下面的问题", "issues": ["规则格式不正确"]}
        mode = "draft" if str(body.get("mode") or "").lower() == "draft" else "enable"
        issues: list[str] = []
        seen: set[str] = set()
        with self.lock:
            targets = {t["id"]: t for t in self.state["targets"]}
            templates = {t["id"]: t for t in self.state["templates"]}
            for i, r in enumerate(rules):
                label = f"第 {i + 1} 条规则"
                if not isinstance(r, dict):
                    issues.append(f"{label}：格式不正确")
                    continue
                rid = str(r.get("id") or "")
                if not rid:
                    issues.append(f"{label}：缺少编号")
                elif rid in seen:
                    issues.append(f"{label}：编号重复")
                seen.add(rid)
                name = str(r.get("name") or "").strip()
                if not name:
                    issues.append(f"{label}：请填写规则名称")
                    name = label
                items = r.get("targets")
                if not isinstance(items, list) or not items:
                    issues.append(f"规则「{name}」：请至少选一个要发到的 QQ 目标")
                    continue
                for j, t in enumerate(items):
                    tid = str(t.get("target_id") or "") if isinstance(t, dict) else ""
                    if not tid:
                        issues.append(f"规则「{name}」第 {j + 1} 个目标：目标格式不对")
                        continue
                    res = targets.get(tid)
                    if res is None:
                        issues.append(f"规则「{name}」第 {j + 1} 个目标：找不到这个 QQ 目标（可能已经删除）")
                        continue
                    if res.get("draft") or not str(res.get("value") or "").strip():
                        issues.append(f"规则「{name}」第 {j + 1} 个目标：草稿目标不能用在规则里")
                    if not res.get("enabled", True):
                        issues.append(f"规则「{name}」第 {j + 1} 个目标：这个目标已停用")
                    tpl_id = str(t.get("template_id") or "")
                    if tpl_id and tpl_id not in templates:
                        issues.append(f"规则「{name}」第 {j + 1} 个目标：指定的模板不存在")
                    if mode == "enable" and tpl_id and tpl_id in templates and tpl_core is not None:
                        ptype = self._platform_types().get(res.get("adapter", ""), "")
                        official = ptype.lower().startswith("qq_official")
                        max_media = 1 if official else int(self.state["settings"].get("max_media_per_batch", 9) or 9)
                        errs, _ = tpl_core.split_issues(
                            tpl_core.validate_template(
                                templates[tpl_id],
                                platform_type=ptype,
                                max_media=max_media,
                                max_length=int(self.state["settings"].get("max_message_length", 1000) or 1000),
                            )
                        )
                        if errs:
                            issues.append(f"规则「{name}」第 {j + 1} 个目标：模板「{templates[tpl_id]['name']}」有问题，请先修正")
        if issues:
            return {"ok": False, "detail": "规则没有保存，请检查下面的问题", "issues": issues}
        # 兜底规则固定在最后（稳定排序，普通规则之间保持原有顺序）
        ordered = sorted(rules, key=lambda r: bool(r.get("fallback")) if isinstance(r, dict) else False)
        with self.lock:
            self.state["rules"] = copy.deepcopy(ordered)
        return {"ok": True, "detail": f"已保存 {len(ordered)} 条规则，立即生效", "issues": []}

    def _rule_errors(
        self, r: dict, *, exclude_id: str = "", mode: str = "enable", extra_targets: list[dict] | None = None
    ) -> list[dict]:
        """单条规则校验（和真实后端 validate_route_detail 一致）：返回 [{path, code, message}]。"""
        errors: list[dict] = []

        def add(path: str, code: str, message: str) -> None:
            errors.append({"path": path, "code": code, "message": message})

        name = str(r.get("name") or "").strip()
        if not name:
            add("name", "missing_name", "请填写规则名称")
        elif len(name) > 60:
            add("name", "name_too_long", "规则名称最多 60 个字")
        rid = str(r.get("id") or "").strip()
        if bool(r.get("fallback")):
            other = next(
                (x for x in self.state["rules"] if x.get("fallback") and str(x.get("id") or "") != (exclude_id or rid)),
                None,
            )
            if other is not None:
                add(
                    "fallback",
                    "fallback_duplicate",
                    f"已经有兜底规则「{other.get('name') or '未命名规则'}」了：一条兜底规则就够用了；要换兜底，先把原来那条的「兜底」取消再保存",
                )
        match = r.get("match") if isinstance(r.get("match"), dict) else {}
        sources = match.get("sources") or []
        if not isinstance(sources, list):
            add("match.sources", "invalid_sources", "来源列表格式不正确")
            sources = []
        for i, s in enumerate(sources):
            if not isinstance(s, dict) or s.get("kind") not in ("private", "group") or not isinstance(s.get("id"), str):
                add(f"match.sources[{i}]", "invalid_source", f"第 {i + 1} 个来源格式不正确（只能是好友或群聊）")
        types = match.get("types") or []
        if not isinstance(types, list):
            add("match.types", "invalid_types", "消息类型列表格式不正确")
            types = []
        for i, t in enumerate(types):
            if t not in ("text", "image", "video_card", "emoji", "voice", "other"):
                add(f"match.types[{i}]", "invalid_type", f"消息类型不正确：{t}")
        for key, label in (("keywords_include", "包含关键词"), ("keywords_exclude", "排除关键词")):
            kws = match.get(key)
            if kws is None:
                continue
            if not isinstance(kws, list):
                add(f"match.{key}", "invalid_keywords", f"{label}格式不正确")
                continue
            if len(kws) > 10:
                add(f"match.{key}", "too_many_keywords", f"{label}最多 10 个")
            for i, item in enumerate(kws):
                if not isinstance(item, str) or not item.strip():
                    add(f"match.{key}[{i}]", "invalid_keywords", f"{label}不能有空白项")
                elif len(item.strip()) > 30:
                    add(f"match.{key}[{i}]", "keyword_too_long", f"{label}「{item.strip()[:10]}…」太长（最多 30 个字）")
        items = r.get("targets")
        if not isinstance(items, list):
            add("targets", "invalid_targets", "目标列表格式不正确")
            items = []
        if not items:
            add("targets", "no_targets", "请至少添加一个转发目标")
        targets = {t["id"]: t for t in list(self.state["targets"]) + list(extra_targets or [])}
        templates = {t["id"]: t for t in self.state["templates"]}
        pt_all = self._platform_types()
        seen: set[str] = set()
        for i, t in enumerate(items):
            base = f"targets[{i}]"
            if not isinstance(t, dict):
                add(base, "invalid_target", f"第 {i + 1} 个目标格式不正确")
                continue
            if t.get("adapter_id"):
                # 手动填写的目标（还没变成目标资源）：平台 + 类型 + 群号 / QQ 号
                ad = str(t.get("adapter_id") or "")
                kind = str(t.get("kind") or "")
                value = str(t.get("target_id") or "").strip()
                if not ad or ad not in pt_all:
                    add(base, "adapter_missing", f"第 {i + 1} 个目标的平台「{ad or '未填写'}」在 AstrBot 里不可用，请换一个平台")
                if kind not in ("group", "private"):
                    add(base, "invalid_target_kind", f"第 {i + 1} 个目标的类型不正确（只能是群聊或私聊）")
                if not value:
                    add(base, "target_missing", f"第 {i + 1} 个目标缺少群号或 QQ 号")
                elif not value.isdigit():
                    add(base, "target_invalid", f"第 {i + 1} 个目标的群号 / QQ 号只能是数字")
                ikey = f"in:{ad}|{kind}|{value}"
                if value and ikey in seen:
                    add(base, "target_duplicate", f"第 {i + 1} 个目标和前面的重复了，同一个目标只需要加一次")
                seen.add(ikey)
                tpl_id = str(t.get("template_id") or "").strip()
                if tpl_id and tpl_id not in templates:
                    add(f"{base}.template_id", "template_missing", f"第 {i + 1} 个目标指定的模板不存在（可能已经删除），请重新选择")
                elif mode != "draft" and tpl_id and tpl_id in templates and tpl_core is not None and value.isdigit():
                    ptype = pt_all.get(ad, "")
                    official = ptype.lower().startswith("qq_official")
                    max_media = 1 if official else int(self.state["settings"].get("max_media_per_batch", 9) or 9)
                    errs, _ = tpl_core.split_issues(
                        tpl_core.validate_template(
                            templates[tpl_id],
                            platform_type=ptype,
                            max_media=max_media,
                            max_length=int(self.state["settings"].get("max_message_length", 1000) or 1000),
                        )
                    )
                    for err in errs:
                        add(
                            f"{base}.template_id",
                            str(err.get("code") or "template_invalid"),
                            f"模板「{templates[tpl_id].get('name') or tpl_id}」不能用：{err.get('message', '')}",
                        )
                continue
            tid = str(t.get("target_id") or "").strip()
            if not tid:
                add(base, "target_missing", f"第 {i + 1} 个目标缺少目标编号")
                continue
            if tid in seen:
                add(base, "target_duplicate", f"第 {i + 1} 个目标和前面的重复了，同一个目标只需要加一次")
                continue
            seen.add(tid)
            res = targets.get(tid)
            if res is None:
                add(base, "target_missing", f"第 {i + 1} 个目标找不到（可能已经删除），请重新选择")
                continue
            label = res.get("display_name") or res.get("value") or tid
            if res.get("draft") or not str(res.get("value") or "").strip():
                add(base, "target_draft", f"目标「{label}」还没填完（草稿目标不能用在规则里）")
            elif not res.get("enabled", True):
                add(base, "target_disabled", f"目标「{label}」已停用，请先启用或换一个目标")
            adapter = str(res.get("adapter") or "")
            pt = self._platform_types()
            if adapter and adapter not in pt:
                add(base, "adapter_missing", f"目标「{label}」的平台「{adapter}」在 AstrBot 里不可用，请换一个目标")
            tpl_id = str(t.get("template_id") or "").strip()
            effective = tpl_id or str(res.get("default_template_id") or "")
            if tpl_id and tpl_id not in templates:
                add(f"{base}.template_id", "template_missing", f"第 {i + 1} 个目标指定的模板不存在（可能已经删除），请重新选择")
            elif mode != "draft" and effective and effective in templates and tpl_core is not None:
                ptype = pt.get(adapter, "")
                official = ptype.lower().startswith("qq_official")
                max_media = 1 if official else int(self.state["settings"].get("max_media_per_batch", 9) or 9)
                errs, _ = tpl_core.split_issues(
                    tpl_core.validate_template(
                        templates[effective],
                        platform_type=ptype,
                        max_media=max_media,
                        max_length=int(self.state["settings"].get("max_message_length", 1000) or 1000),
                    )
                )
                for err in errs:
                    add(
                        f"{base}.template_id" if tpl_id else base,
                        str(err.get("code") or "template_invalid"),
                        f"模板「{templates[effective].get('name') or effective}」不能用：{err.get('message', '')}",
                    )
        return errors

    def save_rule(self, body: dict) -> dict:
        """新建或修改一条规则（单条保存）；失败返回 {ok:false, issues, errors}。"""
        raw = body.get("rule") if isinstance(body.get("rule"), dict) else body
        if not isinstance(raw, dict):
            return {
                "ok": False,
                "detail": "规则没有保存，请检查下面的问题",
                "issues": ["规则格式不正确"],
                "errors": [{"path": "", "code": "invalid", "message": "规则格式不正确"}],
            }
        with self.lock:
            data = copy.deepcopy(raw)
            rid = str(data.get("id") or "").strip()
            is_new = not rid
            if not rid:
                rid = f"route_{uuid.uuid4().hex[:10]}"
            data["id"] = rid
            data["name"] = str(data.get("name") or "").strip()
            data["enabled"] = bool(data.get("enabled", True))
            data["fallback"] = bool(data.get("fallback", False))
            # 手动填写的目标：先换成目标资源（已存在就复用；不存在等校验通过后再加进资源库）
            created_targets: list[dict] = []
            raw_targets = data.get("targets") if isinstance(data.get("targets"), list) else []
            normalized: list = []
            for t in raw_targets:
                if isinstance(t, dict) and t.get("adapter_id") and str(t.get("target_id") or "").strip():
                    ad = str(t.get("adapter_id") or "")
                    kind = str(t.get("kind") or "group")
                    value = str(t.get("target_id") or "").strip()
                    existing = next(
                        (
                            x
                            for x in list(self.state["targets"]) + created_targets
                            if x.get("adapter") == ad and x.get("kind") == kind and str(x.get("value")) == value
                        ),
                        None,
                    )
                    if existing is None:
                        existing = {
                            "id": f"tgt_{uuid.uuid4().hex[:10]}",
                            "adapter": ad,
                            "kind": kind,
                            "value": value,
                            "display_name": str(t.get("display_name") or "").strip(),
                            "remark": "",
                            "enabled": True,
                            "draft": False,
                            "default_template_id": "",
                            "last_test_at": 0,
                            "last_test_ok": None,
                        }
                        created_targets.append(existing)
                    normalized.append({"target_id": existing["id"], "template_id": str(t.get("template_id") or "").strip()})
                else:
                    normalized.append(t)
            data["targets"] = normalized
            mode = "draft" if str(body.get("mode") or "").lower() == "draft" or not data["enabled"] else "enable"
            errors = self._rule_errors(data, exclude_id=rid, mode=mode, extra_targets=created_targets)
            if errors:
                return {
                    "ok": False,
                    "detail": "规则没有保存，请检查下面的问题",
                    "issues": [e["message"] for e in errors],
                    "errors": errors,
                }
            m = data.get("match") if isinstance(data.get("match"), dict) else {}

            def clean_kw(value) -> list[str]:
                out: list[str] = []
                for k in value if isinstance(value, list) else []:
                    text = str(k or "").strip()
                    if text and text not in out:
                        out.append(text)
                return out

            clean = {
                "id": rid,
                "name": data["name"],
                "enabled": data["enabled"],
                "fallback": data["fallback"],
                "match": {
                    "sources": [
                        {"kind": str(s.get("kind")), "id": str(s.get("id") or "").strip()}
                        for s in (m.get("sources") or [])
                        if isinstance(s, dict)
                    ],
                    "types": [str(t) for t in (m.get("types") or []) if isinstance(t, str)],
                    "keywords_include": clean_kw(m.get("keywords_include")),
                    "keywords_exclude": clean_kw(m.get("keywords_exclude")),
                },
                "targets": [
                    {
                        "target_id": str(t.get("target_id") or "").strip(),
                        "template_id": str(t.get("template_id") or "").strip(),
                    }
                    for t in (data.get("targets") or [])
                    if isinstance(t, dict)
                ],
            }
            if created_targets:
                self.state["targets"].extend(created_targets)
            # 修改已有规则时留在原位置；新规则插在兜底规则前面；兜底规则始终排最后
            current = list(self.state["rules"])
            pos = next((i for i, r in enumerate(current) if r.get("id") == rid), -1)
            if pos >= 0:
                current[pos] = clean
            else:
                fb_at = next((i for i, r in enumerate(current) if r.get("fallback")), len(current))
                current.insert(fb_at, clean)
            ordered = [r for r in current if not r.get("fallback")] + [r for r in current if r.get("fallback")]
            self.state["rules"] = ordered
            detail = "新规则已保存，立即生效" if is_new else "规则已保存，立即生效"
            if clean["fallback"]:
                detail += "（兜底规则固定排在最后）"
            elif not clean["enabled"]:
                detail = "规则已保存（当前是停用状态，不会转发）"
            return {
                "ok": True,
                "detail": detail,
                "rule": copy.deepcopy(clean),
                "rules": copy.deepcopy(ordered),
                "issues": [],
                "errors": [],
            }

    def delete_rule(self, body: dict) -> dict:
        rid = str(body.get("id") or body.get("rule_id") or "").strip()
        with self.lock:
            if not any(r.get("id") == rid for r in self.state["rules"]):
                return {"ok": False, "detail": "找不到这条规则（可能已经删除）", "issues": ["找不到这条规则（可能已经删除）"]}
            self.state["rules"] = [r for r in self.state["rules"] if r.get("id") != rid]
            return {"ok": True, "detail": "规则已删除", "rules": copy.deepcopy(self.state["rules"])}

    def reorder_rules(self, body: dict) -> dict:
        ids = body.get("ids") if body.get("ids") is not None else body.get("order")
        with self.lock:
            cur = [r.get("id") for r in self.state["rules"]]
            if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
                return {"ok": False, "detail": "规则顺序没有保存", "issues": ["规则顺序格式不正确"]}
            if len(ids) != len(cur) or sorted(ids) != sorted(cur):
                return {
                    "ok": False,
                    "detail": "规则列表已经变了，请刷新后再调整顺序",
                    "issues": ["规则列表已经变了，请刷新后再调整顺序"],
                }
            by_id = {r["id"]: r for r in self.state["rules"]}
            ordered = [by_id[i] for i in ids]
            fb_pos = [i for i, r in enumerate(ordered) if r.get("fallback")]
            if fb_pos and fb_pos[-1] != len(ordered) - 1:
                return {
                    "ok": False,
                    "detail": "兜底规则必须排在最后",
                    "issues": ["兜底规则必须排在最后，不能移到其它规则前面"],
                }
            self.state["rules"] = ordered
            return {"ok": True, "detail": "规则顺序已保存，立即生效", "rules": copy.deepcopy(ordered)}

    def test_rule(self, body: dict) -> dict:
        rid = str(body.get("id") or body.get("rule_id") or "").strip()
        with self.lock:
            self._tick()
            rule = next((r for r in self.state["rules"] if r.get("id") == rid), None)
            if rule is None:
                return {"ok": False, "detail": "找不到这条规则（可能已经删除）"}
            if self.state["account"]["state"] != "online":
                return {"ok": False, "detail": "还没有登录抖音，登录后才能测试发送"}
            targets = {t["id"]: t for t in self.state["targets"]}
            names: list[str] = []
            fails: list[str] = []
            for t in rule.get("targets") or []:
                res = targets.get(str(t.get("target_id") or "")) if isinstance(t, dict) else None
                if res is None or res.get("draft") or not res.get("enabled", True):
                    continue
                label = res.get("display_name") or res.get("value") or res["id"]
                if str(res.get("value")) == "123456789":
                    fails.append(f"{label}：对方群还没有拉机器人进群")
                else:
                    names.append(label)
            if not names and not fails:
                return {"ok": False, "detail": "这条规则现在没有能发送的目标（目标不存在、未填完或已停用），请先改好规则再测试"}
            if names:
                self.state["events"].insert(
                    0,
                    {
                        "ts": _now(),
                        "kind": "forwarded",
                        "kind_text": "已送达",
                        "ok": True,
                        "summary": f"本地预览：模拟发送测试消息到 {'、'.join(names)}",
                        "detail": {"message_id": "test", "route_id": rid, "target": "", "attempts": 1},
                    },
                )
            if fails:
                return {
                    "ok": False,
                    "detail": f"已发到 {len(names)} 个目标，{len(fails)} 个失败：" + "；".join(fails),
                    "sent": len(names),
                    "failed": len(fails),
                }
            return {
                "ok": True,
                "detail": f"本地预览：不会真的发出。测试消息已发到 {'、'.join(names)}，请到那边看看收到没有。",
                "sent": len(names),
                "failed": 0,
            }

    # ---- 目标资源 ----
    def targets(self) -> dict:
        with self.lock:
            return {
                "ok": True,
                "targets": [self._target_dict(t) for t in self.state["targets"]],
                "default_adapter": "aiocqhttp",
                "platforms": copy.deepcopy(self.state["platforms"]),
            }

    def save_target(self, body: dict) -> dict:
        data = dict(body.get("target") if isinstance(body.get("target"), dict) else body)
        with self.lock:
            pt = self._platform_types()
            tid = str(data.get("id") or "").strip()
            existing = next((t for t in self.state["targets"] if t["id"] == tid), None) if tid else None
            adapter = str(data.get("adapter") or data.get("adapter_id") or (existing or {}).get("adapter") or "aiocqhttp").strip()
            kind = str(data.get("kind") or (existing or {}).get("kind") or "group").strip()
            value = str(data.get("value") or data.get("target_id") or "").strip()
            draft = bool(data.get("draft", False)) or not value
            display_name = str(data.get("display_name") or "").strip()
            remark = str(data.get("remark") or "").strip()
            enabled = bool(data.get("enabled", True))
            default_template_id = str(data.get("default_template_id") or "").strip()
            issues: list[str] = []
            if adapter not in pt:
                issues.append(f"平台「{adapter}」在 AstrBot 里不可用")
            if kind not in ("group", "private"):
                issues.append("目标类型只能是群聊或私聊")
            if pt.get(adapter, "").lower().startswith("qq_official") and kind != "group":
                issues.append("QQ 官方机器人只能发到群聊")
            if value and not value.isdigit():
                issues.append("群号 / QQ 号必须是数字")
            if default_template_id and default_template_id not in {t["id"] for t in self.state["templates"]}:
                issues.append(f"目标「{display_name or value or tid}」的默认模板不存在")
            if not draft:
                for other in self.state["targets"]:
                    if other["id"] == tid or other.get("draft"):
                        continue
                    if (other["adapter"], other["kind"], other["value"]) == (adapter, kind, value):
                        name = other.get("display_name") or other.get("value")
                        return {
                            "ok": False,
                            "detail": f"这个群/QQ 已经有目标「{name}」了，直接用它就行",
                            "issues": [f"目标「{name}」已存在（同一个平台、类型和编号）"],
                        }
            if issues:
                return {"ok": False, "detail": "目标没有保存，请检查下面的问题", "issues": issues}
            res = {
                "id": tid or f"tgt_{len(self.state['targets']) + 1:02d}{int(_now()) % 10000:04d}",
                "adapter": adapter,
                "kind": kind,
                "value": value,
                "display_name": display_name,
                "remark": remark,
                "enabled": enabled,
                "draft": draft,
                "default_template_id": default_template_id,
                "last_test_at": (existing or {}).get("last_test_at", 0.0),
                "last_test_ok": (existing or {}).get("last_test_ok"),
            }
            if existing is not None:
                self.state["targets"] = [res if t["id"] == tid else t for t in self.state["targets"]]
            else:
                self.state["targets"].append(res)
            detail = "草稿目标已保存（还没填完，不能用在规则里）" if draft else "目标已保存"
            return {"ok": True, "detail": detail, "target": self._target_dict(res), "issues": []}

    def delete_target(self, body: dict) -> dict:
        tid = str(body.get("id") or body.get("target_id") or "").strip()
        with self.lock:
            res = next((t for t in self.state["targets"] if t["id"] == tid), None)
            if res is None:
                return {"ok": False, "detail": "找不到这个目标（可能已经删除）"}
            used = [r.get("name", "未命名规则") for r in self.state["rules"] if any(isinstance(t, dict) and t.get("target_id") == tid for t in (r.get("targets") or []))]
            if used:
                shown = "、".join(used[:3]) + ("…" if len(used) > 3 else "")
                return {"ok": False, "detail": f"还有 {len(used)} 条规则在用这个目标（{shown}），请先在规则里移除"}
            self.state["targets"] = [t for t in self.state["targets"] if t["id"] != tid]
            return {"ok": True, "detail": "目标已删除"}

    def test_target(self, body: dict) -> dict:
        tid = str(body.get("id") or body.get("target_id") or "").strip()
        with self.lock:
            res = next((t for t in self.state["targets"] if t["id"] == tid), None)
            if res is None:
                return {"ok": False, "detail": "找不到这个目标（可能已经删除）"}
            if res.get("draft") or not str(res.get("value") or "").strip():
                return {"ok": False, "detail": "这个目标还没填完（缺少群号或 QQ 号），先补全再测试"}
            ok = str(res.get("value")) != "123456789"
            res["last_test_at"] = _now()
            res["last_test_ok"] = ok
            d = self._target_dict(res)
            if ok:
                detail = f"测试消息已发到 {d['label']}，请到那边看看收到没有。"
            else:
                detail = "发送失败：对方群还没有拉机器人进群"
            return {"ok": ok, "detail": detail, "target": d}

    # ---- 模板 ----
    def _template_limits(self) -> dict:
        s = self.state["settings"]
        return {
            "max_media": int(s.get("max_media_per_batch", 9) or 9),
            "official_max_media": 1,
            "max_buttons_per_row": getattr(tpl_core, "MAX_BUTTONS_PER_ROW", 5),
            "max_length": int(s.get("max_message_length", 1000) or 1000),
        }

    def templates(self) -> dict:
        with self.lock:
            return {
                "ok": True,
                "templates": copy.deepcopy(self.state["templates"]),
                "presets": _presets(),
                "placeholders": _placeholders(),
                "limits": self._template_limits(),
            }

    def save_template(self, body: dict) -> dict:
        raw = dict(body.get("template") if isinstance(body.get("template"), dict) else body)
        if tpl_core is None:
            return {"ok": False, "detail": "预览环境缺少模板校验模块，无法保存模板"}
        with self.lock:
            tid = str(raw.get("id") or "").strip()
            if tid == "tpl_default":
                return {
                    "ok": False,
                    "detail": "内置默认模板不能修改，请复制一份再改",
                    "issues": [{"path": "", "block_id": "", "severity": "error", "code": "builtin", "message": "内置默认模板不能修改，请复制一份再改"}],
                }
            existing = next((t for t in self.state["templates"] if t["id"] == tid), None) if tid else None
            now = _now()
            preset_id = str(raw.get("preset") or "").strip()
            if not tid and preset_id and raw.get("blocks") is None:
                tpl = tpl_core.template_from_preset(preset_id, name=str(raw.get("name") or ""))
                if tpl is None:
                    return {"ok": False, "detail": "找不到这个预设", "issues": [], "warnings": []}
            else:
                tpl = tpl_core.Template.from_dict(raw)
                tpl.id = tid or tpl.id
                tpl.builtin = False
                tpl.created_at = existing["created_at"] if existing is not None else now
                tpl.updated_at = now
            if existing is not None:
                tpl.created_at = existing["created_at"]
            limits = self._template_limits()
            ptype = str(raw.get("platform_type") or "").strip()
            max_media = 1 if ptype.lower().startswith("qq_official") else limits["max_media"]
            issues = tpl_core.validate_template(
                tpl, platform_type=ptype, max_media=max_media, max_length=limits["max_length"]
            )
            errors, warnings = tpl_core.split_issues(issues)
            if errors:
                return {
                    "ok": False,
                    "detail": "模板没有保存，请先修正标红的问题",
                    "issues": issues,
                    "warnings": warnings,
                }
            d = tpl.to_dict()
            if existing is not None:
                self.state["templates"] = [d if t["id"] == existing["id"] else t for t in self.state["templates"]]
            else:
                self.state["templates"].append(d)
            detail = "模板已保存" if not warnings else "模板已保存（有提示项，可以继续使用）"
            return {"ok": True, "detail": detail, "template": d, "issues": [], "warnings": warnings}

    def delete_template(self, body: dict) -> dict:
        tid = str(body.get("id") or body.get("template_id") or "").strip()
        if tid == "tpl_default":
            return {"ok": False, "detail": "内置默认模板不能删除"}
        with self.lock:
            if tid not in {t["id"] for t in self.state["templates"]}:
                return {"ok": False, "detail": "找不到这个模板（可能已经删除）"}
            used = [f"规则「{r.get('name', '未命名规则')}」" for r in self.state["rules"] if any(isinstance(t, dict) and t.get("template_id") == tid for t in (r.get("targets") or []))]
            used += [f"目标「{t.get('display_name') or t.get('value') or t['id']}」" for t in self.state["targets"] if t.get("default_template_id") == tid]
            if used:
                shown = "、".join(used[:3]) + ("…" if len(used) > 3 else "")
                return {"ok": False, "detail": f"还有 {len(used)} 处在用这个模板（{shown}），请先改掉再删"}
            self.state["templates"] = [t for t in self.state["templates"] if t["id"] != tid]
            return {"ok": True, "detail": "模板已删除"}

    def preview_template(self, body: dict) -> dict:
        raw = body.get("template") if isinstance(body.get("template"), dict) else body
        data = dict(raw) if isinstance(raw, dict) else {}
        if tpl_core is None:
            blocks = data.get("blocks") or []
            lines = [str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") in ("text", "title", "desc", "link")]
            text = "\n".join(x for x in lines if x)
            return {
                "ok": True,
                "issues": [],
                "errors": [],
                "warnings": [],
                "rendered": {"text": text, "lines": text.split("\n") if text else [], "media": [], "empty": not text},
                "max_length": int(self.state["settings"].get("max_message_length", 1000) or 1000),
                "max_media": int(self.state["settings"].get("max_media_per_batch", 9) or 9),
                "fallback": False,
            }
        with self.lock:
            if data.get("blocks") is None:
                tid = str(data.get("template_id") or data.get("id") or "").strip()
                found = next((t for t in self.state["templates"] if t["id"] == tid), None) if tid else None
                if found is not None:
                    data = {**data, "blocks": found["blocks"], "name": data.get("name") or found["name"]}
                elif str(data.get("preset") or "").strip():
                    preset = tpl_core.preset_by_id(str(data["preset"]))
                    if preset is not None:
                        data = {**data, "blocks": copy.deepcopy(preset["blocks"]), "name": data.get("name") or preset["name"]}
            ptype = str(data.get("platform_type") or "")
            official = ptype.lower().startswith("qq_official")
            max_media = 1 if official else int(self.state["settings"].get("max_media_per_batch", 9) or 9)
            max_length = int(self.state["settings"].get("max_message_length", 1000) or 1000)
            issues = tpl_core.validate_template(data, platform_type=ptype, max_media=max_media, max_length=max_length, require_name=False)
            errors, warnings = tpl_core.split_issues(issues)
            msg = _preview_sample(body.get("sample"))
            if errors:
                used = next((t for t in self.state["templates"] if t["id"] == "tpl_default"), None) or data
            else:
                used = data
            rendered = tpl_core.render_template(used, msg, max_length=max_length)
            text = rendered.text if rendered is not None else ""
            media = [{"type": m.type, "url": m.url, "cover": m.cover} for m in (rendered.media if rendered is not None else [])]
            return {
                "ok": True,
                "issues": issues,
                "errors": errors,
                "warnings": warnings,
                "rendered": {"text": text, "lines": text.split("\n") if text else [], "media": media, "empty": rendered is None},
                "max_length": max_length,
                "max_media": max_media,
                "fallback": bool(errors),
            }

    # ---- 待处理事项 ----
    def pending(self) -> dict:
        with self.lock:
            self._tick()
            items = copy.deepcopy(self.state["pending"])
            return {"ok": True, "items": items, "count": len(items)}

    def _find_pending(self, iid: str) -> dict | None:
        return next((it for it in self.state["pending"] if it.get("id") == iid), None)

    def retry_pending(self, body: dict) -> dict:
        iid = str(body.get("id") or "").strip()
        with self.lock:
            self._tick()
            if not iid.startswith("job:"):
                if iid == "login":
                    return {"ok": False, "detail": "登录失效需要重新扫码登录，不能重试", "item": None, "changed": False}
                item = self._find_pending(iid)
                if item is not None:
                    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
                    if item.get("retryable") and detail.get("job_id"):
                        self.state["pending"].remove(item)
                        self.state["queue"]["retrying"] = int(self.state["queue"].get("retrying", 0)) + 1
                        self.state["events"].insert(
                            0,
                            {
                                "ts": _now(),
                                "kind": "state",
                                "kind_text": "状态变化",
                                "ok": True,
                                "summary": "已重新拉取媒体并重新加入队列",
                                "detail": {"job_id": detail.get("job_id"), "message_id": detail.get("message_id", "")},
                            },
                        )
                        self.state["logs"].insert(0, {"ts": _now(), "level": "INFO", "msg": "已重新拉取媒体并重新加入发送队列"})
                        return {"ok": True, "detail": "已重新拉取媒体并重新加入发送队列，马上重试", "item": None, "changed": True}
                    return {"ok": False, "detail": "这类问题没有立即重试，请处理后忽略", "item": copy.deepcopy(item), "changed": False}
                return {"ok": False, "detail": "找不到这条待处理事项（可能已经处理）", "item": None, "changed": False}
            item = self._find_pending(iid)
            if item is None:
                return {"ok": True, "detail": "这条任务已经不在队列里（可能已经发送成功）", "item": None, "changed": False}
            if item.get("status") == "retrying":
                return {"ok": True, "detail": "已经在发送队列里了", "item": copy.deepcopy(item), "changed": False}
            if item.get("status") != "failed" or not item.get("retryable"):
                return {
                    "ok": False,
                    "detail": "这种失败重试也没用，请检查原因后忽略",
                    "item": copy.deepcopy(item),
                    "changed": False,
                }
            item["status"] = "retrying"
            item["status_text"] = "正在自动重试"
            item["retryable"] = False
            item["actions"] = []
            item["next_retry_at"] = _now() + 8
            self.state["queue"]["retrying"] = int(self.state["queue"].get("retrying", 0)) + 1
            self.state["events"].insert(
                0,
                {
                    "ts": _now(),
                    "kind": "state",
                    "kind_text": "状态变化",
                    "ok": True,
                    "summary": f"已把发送失败重新加入队列（{item.get('target_text') or item.get('target')}）",
                    "detail": {
                        "job_id": item.get("job_id", ""),
                        "message_id": item.get("message_id", ""),
                        "target": item.get("target", ""),
                    },
                },
            )
            return {"ok": True, "detail": "已重新加入发送队列，马上重试", "item": copy.deepcopy(item), "changed": True}

    def ignore_pending(self, body: dict) -> dict:
        iid = str(body.get("id") or "").strip()
        with self.lock:
            self._tick()
            if iid == "login":
                return {"ok": False, "detail": "登录失效需要重新扫码登录，不能忽略", "item": None, "changed": False}
            item = self._find_pending(iid)
            if item is None:
                return {"ok": True, "detail": "这条已经忽略过了", "item": None, "changed": False}
            self.state["pending"].remove(item)
            was_retrying = item.get("status") == "retrying"
            if was_retrying:
                self.state["queue"]["retrying"] = max(0, int(self.state["queue"].get("retrying", 0)) - 1)
            if item.get("type") == "send_failed":
                self.state.setdefault("ignored_jobs", []).append(copy.deepcopy(item))
            else:
                self.state.setdefault("ignored_issues", []).append(copy.deepcopy(item))
            if item.get("type") == "send_failed":
                self.state["queue"]["ignored"] = int(self.state["queue"].get("ignored", 0)) + 1
                self.state["metrics"]["today"]["ignored"] = int(self.state["metrics"]["today"].get("ignored", 0)) + 1
                self.state["metrics"]["total"]["ignored"] = int(self.state["metrics"]["total"].get("ignored", 0)) + 1
                summary = f"已忽略发送失败（{item.get('target_text') or item.get('target')}）：{item.get('error', '')}"
                detail = {
                    "job_id": item.get("job_id", ""),
                    "message_id": item.get("message_id", ""),
                    "route_id": item.get("route_id", ""),
                    "target": item.get("target", ""),
                    "error": item.get("error", ""),
                }
            else:
                summary = f"已忽略{item.get('type_text') or '问题'}：{item.get('summary', '')}"
                detail = {"issue_id": iid, "type": item.get("type", ""), "summary": item.get("summary", "")}
            self.state["events"].insert(
                0,
                {"ts": _now(), "kind": "ignored", "kind_text": "已忽略", "ok": True, "summary": summary, "detail": detail},
            )
            ignored = copy.deepcopy(item)
            ignored.update({"status": "ignored", "status_text": "已忽略", "retryable": False, "ignorable": False, "actions": []})
            return {"ok": True, "detail": "已忽略，不再出现在待处理里", "item": ignored, "changed": True}

    def restore_pending(self, body: dict) -> dict:
        iid = str(body.get("id") or "").strip()
        with self.lock:
            self._tick()
            if iid == "login":
                return {"ok": False, "detail": "登录失效不能撤销忽略，请重新扫码登录", "item": None, "changed": False}
            if iid.startswith("job:"):
                for job in self.state.get("ignored_jobs", []):
                    if f"job:{job.get('job_id')}" == iid:
                        item = copy.deepcopy(job)
                        item.update({"status": "failed", "status_text": "已放弃", "retryable": True, "ignorable": True, "actions": ["retry", "ignore"]})
                        self.state["pending"].append(item)
                        self.state["ignored_jobs"].remove(job)
                        self.state["queue"]["ignored"] = max(0, int(self.state["queue"].get("ignored", 0)) - 1)
                        self.state["events"].insert(
                            0,
                            {
                                "ts": _now(),
                                "kind": "state",
                                "kind_text": "状态变化",
                                "ok": True,
                                "summary": f"已撤销忽略（{item.get('target_text') or item.get('target')}）",
                                "detail": {"job_id": job.get("job_id", ""), "target": job.get("target", "")},
                            },
                        )
                        return {"ok": True, "detail": "已撤销忽略，重新出现在待处理里", "item": item, "changed": True}
                return {"ok": False, "detail": "找不到这条记录（可能已经清理）", "item": None, "changed": False}
            item = self._find_pending(iid)
            if item is not None:
                if item.get("status") != "ignored":
                    return {"ok": True, "detail": "这条没有被忽略", "item": copy.deepcopy(item), "changed": False}
                item.update({"status": "open", "status_text": "待处理", "retryable": bool((item.get("detail") or {}).get("job_id")), "ignorable": True, "actions": ["retry", "ignore"] if (item.get("detail") or {}).get("job_id") else ["ignore"]})
                self.state["events"].insert(
                    0,
                    {
                        "ts": _now(),
                        "kind": "state",
                        "kind_text": "状态变化",
                        "ok": True,
                        "summary": f"已撤销忽略：{item.get('type_text') or '问题'}（{item.get('summary', '')}）",
                        "detail": {"issue_id": iid, "type": item.get("type", "")},
                    },
                )
                return {"ok": True, "detail": "已撤销忽略，重新出现在待处理里", "item": copy.deepcopy(item), "changed": True}
            for gone in self.state.get("ignored_issues", []):
                if gone.get("id") == iid:
                    restored = copy.deepcopy(gone)
                    restored.update({"status": "open", "status_text": "待处理", "retryable": bool((restored.get("detail") or {}).get("job_id")), "ignorable": True, "actions": ["retry", "ignore"] if (restored.get("detail") or {}).get("job_id") else ["ignore"]})
                    self.state["pending"].append(restored)
                    self.state["ignored_issues"].remove(gone)
                    self.state["events"].insert(
                        0,
                        {
                            "ts": _now(),
                            "kind": "state",
                            "kind_text": "状态变化",
                            "ok": True,
                            "summary": f"已撤销忽略：{restored.get('type_text') or '问题'}（{restored.get('summary', '')}）",
                            "detail": {"issue_id": iid, "type": restored.get("type", "")},
                        },
                    )
                    return {"ok": True, "detail": "已撤销忽略，重新出现在待处理里", "item": restored, "changed": True}
            return {"ok": False, "detail": "找不到这条记录（可能已经清理）", "item": None, "changed": False}

    def retry_all_pending(self) -> dict:
        with self.lock:
            self._tick()
            retried = 0
            skipped = 0
            media_retried = 0
            # 先处理能重新拉取的媒体下载失败（重新拉取媒体再发一次）
            for item in list(self.state["pending"]):
                if item.get("type") != "media_download_failed":
                    continue
                detail_data = item.get("detail") if isinstance(item.get("detail"), dict) else {}
                if not (item.get("retryable") and detail_data.get("job_id")):
                    continue
                self.state["pending"].remove(item)
                self.state["queue"]["retrying"] = int(self.state["queue"].get("retrying", 0)) + 1
                self.state["events"].insert(
                    0,
                    {
                        "ts": _now(),
                        "kind": "state",
                        "kind_text": "状态变化",
                        "ok": True,
                        "summary": "已重新拉取媒体并重新加入队列",
                        "detail": {"job_id": detail_data.get("job_id"), "message_id": detail_data.get("message_id", "")},
                    },
                )
                retried += 1
                media_retried += 1
            for item in list(self.state["pending"]):
                if item.get("type") != "send_failed" or item.get("status") != "failed":
                    continue
                if not item.get("retryable"):
                    skipped += 1
                    continue
                item["status"] = "retrying"
                item["status_text"] = "正在自动重试"
                item["retryable"] = False
                item["actions"] = []
                item["next_retry_at"] = _now() + 8
                self.state["queue"]["retrying"] = int(self.state["queue"].get("retrying", 0)) + 1
                retried += 1
            if retried:
                note = f"已把 {retried} 条发送失败重新加入队列"
                if media_retried:
                    note += f"（其中 {media_retried} 条重新拉取媒体）"
                detail_data = {"retried": retried}
                if media_retried:
                    detail_data["media_retried"] = media_retried
                self.state["events"].insert(
                    0,
                    {
                        "ts": _now(),
                        "kind": "state",
                        "kind_text": "状态变化",
                        "ok": True,
                        "summary": note,
                        "detail": detail_data,
                    },
                )
                detail = f"已把 {retried} 条失败重新加入发送队列"
                if media_retried:
                    detail += f"（其中 {media_retried} 条重新拉取媒体）"
                if skipped:
                    detail += f"；另有 {skipped} 条重试也没用，请查看后忽略"
            elif skipped:
                detail = f"没有可以重试的失败（{skipped} 条重试也没用，请查看后忽略）"
            else:
                detail = "没有可以重试的失败"
            return {"ok": True, "retried": retried, "media_retried": media_retried, "skipped": skipped, "detail": detail}

    # ---- 指标 / 设置 ----
    def metrics(self) -> dict:
        with self.lock:
            self._tick()
            return {"ok": True, **self._metrics_snapshot()}

    def save_settings(self, body: dict) -> dict:
        patch = body.get("settings")
        if not isinstance(patch, dict):
            return {"ok": False, "detail": "设置没有保存，请检查下面的问题", "issues": ["设置格式不正确"]}
        limits = {
            "rate_limit_per_target_per_min": (0, 600, "每个目标每分钟条数"),
            "rate_limit_global_per_min": (0, 6000, "全局每分钟条数"),
            "retry_max_attempts": (1, 10, "最多尝试次数（含首次）"),
            "recovery_conversations": (1, 500, "补回检查的会话数"),
            "recovery_messages": (1, 500, "每个会话补回的条数"),
            "max_message_length": (1, 3500, "每条 QQ 消息最多字数"),
            "max_media_per_batch": (1, 30, "每批最多媒体数"),
        }
        issues: list[str] = []
        with self.lock:
            known = self.state["settings"]
            for key, value in patch.items():
                if key not in known:
                    issues.append(f"未知设置项：{key}")
                elif key in limits:
                    low, high, label = limits[key]
                    if not isinstance(value, (int, float)) or isinstance(value, bool) or not low <= value <= high:
                        issues.append(f"{label}必须是 {low} 到 {high} 之间的数字")
                elif key == "dedupe_window_seconds":
                    if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                        issues.append("去重窗口必须是 0 或正数（秒）")
                elif key == "retry_backoff_seconds":
                    if not isinstance(value, list):
                        issues.append("重试间隔必须是列表（秒）")
                    elif any(not isinstance(x, (int, float)) or isinstance(x, bool) or x < 0 or x > 86400 for x in value):
                        issues.append("重试间隔必须是 0–86400 秒之间的数字")
                elif key == "recovery_enabled":
                    if not isinstance(value, bool):
                        issues.append("断线补回开关必须是开或关")
                elif key == "log_level":
                    if value not in ("DEBUG", "INFO", "WARNING", "ERROR"):
                        issues.append("日志级别必须是 DEBUG / INFO / WARNING / ERROR")
                elif key == "alert_target" and not isinstance(value, str):
                    issues.append("告警会话必须是文本")
            if "retry_max_attempts" in patch or "retry_backoff_seconds" in patch:
                merged = {**known, **patch}
                attempts = merged.get("retry_max_attempts")
                waits = merged.get("retry_backoff_seconds")
                if isinstance(attempts, int) and isinstance(waits, list) and len(waits) != attempts - 1:
                    if attempts - 1 == 0:
                        issues.append("最多尝试 1 次（含首次）表示不自动重试，重试间隔请留空")
                    else:
                        issues.append(f"重试间隔的个数要和尝试次数对应：最多尝试 {attempts} 次（含首次）需要 {attempts - 1} 个间隔，现在有 {len(waits)} 个")
            if issues:
                return {"ok": False, "detail": "设置没有保存，请检查下面的问题", "issues": issues}
            known.update(copy.deepcopy(patch))
            detail = "设置已保存并立即生效"
            if any(str(p.get("type", "")).lower().startswith("qq_official") for p in self.state["platforms"]) and int(known.get("max_media_per_batch", 9) or 9) > 1:
                detail += "（QQ 官方机器人每条消息仍最多 1 个媒体，不受这项影响）"
        return {"ok": True, "detail": detail}

    # ---- 活动 / 日志 ----
    def activity(self, query: dict) -> dict:
        kind = (query.get("kind") or "").strip()
        ok = (query.get("ok") or "").strip().lower()
        q = (query.get("q") or "").strip().lower()
        try:
            limit = max(1, min(int(query.get("limit") or 100), 500))
        except ValueError:
            limit = 100
        with self.lock:
            self._tick()
            items = self.state["events"]
        kinds = ("received", "forwarded", "failed", "media_failed", "recovered", "state", "skipped", "ignored")
        counts: dict[str, int] = {k: 0 for k in kinds}
        for e in items:
            k = str(e.get("kind") or "")
            counts[k] = counts.get(k, 0) + 1
        out = []
        for e in items:
            if kind and e["kind"] != kind:
                continue
            if ok in ("true", "false") and bool(e["ok"]) != (ok == "true"):
                continue
            if q and q not in e["summary"].lower():
                continue
            out.append(copy.deepcopy(e))
        # 每条记录只有一个类型：各类型之和 = total = 全部（筛选胶囊一定加得平）
        return {"ok": True, "events": out[:limit], "counts": counts, "total": sum(counts.values())}

    def logs(self, query: dict) -> dict:
        level = (query.get("level") or "").strip().upper()
        q = (query.get("q") or "").strip().lower()
        try:
            limit = max(1, min(int(query.get("limit") or 200), 500))
        except ValueError:
            limit = 200
        order = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
        with self.lock:
            items = self.state["logs"]
        out = []
        for line in items:
            if level and level != "ALL" and order.get(line["level"], 0) < order.get(level, 0):
                continue
            if q and q not in line["msg"].lower():
                continue
            out.append(dict(line))
        return {"ok": True, "lines": out[:limit]}

    # ---- 补拉 / 测试 / 列表 ----
    def recover(self) -> dict:
        report = {
            "reason": "manual",
            "reason_text": "手动补拉",
            "gap_seconds": 0,
            "conversations": 50,
            "recovered": 0,
            "ok": True,
            "note": "",
            "conversations_detail": [],
        }
        with self.lock:
            self.state["events"].insert(
                0,
                {
                    "ts": _now(),
                    "kind": "recovered",
                    "kind_text": "断线补回",
                    "ok": True,
                    "summary": "手动补拉：检查了 50 个会话，没有漏掉的消息（只记录，不转发）",
                    "detail": dict(report),
                },
            )
        return {
            "ok": True,
            "detail": "手动补拉：检查了 50 个会话，没有漏掉的消息（只记录，不转发）",
            "report": report,
        }

    def test_send(self, body: dict) -> dict:
        tid = str(body.get("target_id") or body.get("id") or "").strip()
        raw = str(body.get("target") or "").strip()
        with self.lock:
            if tid:
                res = next((t for t in self.state["targets"] if t["id"] == tid), None)
                if res is None:
                    return {"ok": False, "detail": "找不到这个目标（可能已经删除）"}
                if res.get("draft") or not str(res.get("value") or "").strip():
                    return {"ok": False, "detail": "这个目标还没填完（缺少群号或 QQ 号），先补全再测试"}
                mtype = "GroupMessage" if res.get("kind") == "group" else "FriendMessage"
                raw = f"{res['adapter']}:{mtype}:{res['value']}"
            if not raw:
                return {"ok": False, "detail": "请告诉我要发到哪个 QQ 群或私聊"}
            parts = raw.split(":")
            if len(parts) != 3 or not parts[0] or not parts[2].isdigit():
                return {"ok": False, "detail": "目标格式不对：请填 QQ 群号，或写成「平台:群:群号」"}
            adapter, mtype, value = parts
            kind = "群" if mtype.lower().startswith("group") else "私聊"
            name = "NapCat（QQ）" if adapter == "aiocqhttp" else adapter
            self.state["events"].insert(
                0,
                {
                    "ts": _now(),
                    "kind": "forwarded",
                    "kind_text": "已送达",
                    "ok": True,
                    "summary": f"本地预览：模拟发送测试消息到 {name} {kind} {value}",
                    "detail": {"message_id": "test", "route_id": "", "target": raw, "attempts": 1},
                },
            )
        return {"ok": True, "detail": f"本地预览：不会真的发出。已模拟把测试消息发到 {name} {kind} {value}。"}

    def alert_test(self) -> dict:
        with self.lock:
            target = str(self.state["settings"].get("alert_target") or "").strip()
            if not target:
                return {"ok": False, "detail": "还没有选告警通知会话：先在上面选一个会话，再点「发送测试告警」"}
            parts = target.split(":")
            who = target
            if len(parts) == 3:
                name = next(
                    (
                        t.get("display_name")
                        for t in self.state["targets"]
                        if t.get("adapter") == parts[0]
                        and t.get("kind") == ("group" if parts[1].lower().startswith("group") else "private")
                        and str(t.get("value")) == parts[2]
                        and t.get("display_name")
                    ),
                    "",
                )
                who = name or f"{PLATFORM_NAMES.get(parts[0], parts[0])} · {'群聊' if parts[1].lower().startswith('group') else '私聊'} {parts[2]}"
            self.state["logs"].insert(0, {"ts": _now(), "level": "INFO", "msg": f"测试告警已发到 {who}"})
            return {"ok": True, "detail": f"测试告警已发到 {who}，请到那边看看收到没有"}

    def friends(self) -> dict:
        if self.state["account"]["state"] != "online":
            return {"ok": False, "friends": [], "detail": "还没有登录抖音，登录后才能读取好友"}
        with self.lock:
            return {"ok": True, "friends": copy.deepcopy(self.state["friends"])}

    def groups(self) -> dict:
        if self.state["account"]["state"] != "online":
            return {"ok": False, "groups": [], "detail": "还没有登录抖音，登录后才能读取群聊"}
        with self.lock:
            return {"ok": True, "groups": copy.deepcopy(self.state["groups"])}

    def platforms(self) -> dict:
        with self.lock:
            return {"ok": True, "platforms": copy.deepcopy(self.state["platforms"])}

    def migrate(self) -> dict:
        return {
            "ok": True,
            "detail": "没有需要转换的旧数据",
            "report": {"migrated": False, "routes": 0, "targets": 0, "templates": 0, "warnings": [], "dropped": [], "discarded": []},
        }


# ----------------------------------------------------------------------
# HTTP
# ----------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    static_dir = DEFAULT_STATIC
    mock = MockState()
    preview_mode = "fake"

    def log_message(self, fmt: str, *args) -> None:  # 安静一点
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: dict, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/plugin/page/bridge-sdk.js":
            js = BRIDGE_JS.replace("__PREVIEW_MODE__", self.preview_mode)
            self._send(200, js.encode("utf-8"), "application/javascript; charset=utf-8")
            return
        if path.startswith("/api/mock/"):
            self._mock("GET", path[len("/api/mock/"):], parse_qs(parsed.query), {})
            return
        self._static(path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if path.startswith("/api/mock/"):
            self._mock("POST", path[len("/api/mock/"):], parse_qs(parsed.query), body)
            return
        self._send(404, b"not found", "text/plain; charset=utf-8")

    def _static(self, path: str) -> None:
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        target = (self.static_dir / rel).resolve()
        root = self.static_dir.resolve()
        if root not in target.parents and target != root:
            self._send(403, b"forbidden", "text/plain; charset=utf-8")
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            self._send(404, "找不到页面，请先在 ui 目录执行 npm run build".encode(), "text/plain; charset=utf-8")
            return
        suffix = target.suffix.lower()
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".json": "application/json; charset=utf-8",
        }.get(suffix, "application/octet-stream")
        self._send(200, target.read_bytes(), ctype)

    def _mock(self, method: str, route: str, query: dict, body: dict) -> None:
        q = {k: v[-1] for k, v in query.items() if v}
        m = self.mock
        try:
            if method == "GET":
                table = {
                    "status": lambda: m.status(),
                    "rules": lambda: {"ok": True, "rules": copy.deepcopy(m.state["rules"])},
                    "settings": lambda: {"ok": True, "settings": copy.deepcopy(m.state["settings"])},
                    "activity": lambda: m.activity(q),
                    "logs": lambda: m.logs(q),
                    "friends": m.friends,
                    "groups": m.groups,
                    "platforms": m.platforms,
                    "targets": m.targets,
                    "templates": m.templates,
                    "pending": m.pending,
                    "metrics": m.metrics,
                }
                fn = table.get(route)
                if fn is None:
                    self._json({"ok": False, "detail": "未找到该路由"}, 404)
                    return
                self._json(fn())
                return
            table = {
                "account/qrcode": m.qrcode,
                "account/login": lambda: m.login(body),
                "account/logout": m.logout,
                "account/reconnect": m.reconnect,
                "rules": lambda: m.save_rules(body),
                "rules/save": lambda: m.save_rule(body),
                "rules/delete": lambda: m.delete_rule(body),
                "rules/reorder": lambda: m.reorder_rules(body),
                "rules/test": lambda: m.test_rule(body),
                "settings": lambda: m.save_settings(body),
                "recovery/run": m.recover,
                "test/send": lambda: m.test_send(body),
                "migrate/legacy": m.migrate,
                "targets": lambda: m.save_target(body),
                "targets/delete": lambda: m.delete_target(body),
                "targets/test": lambda: m.test_target(body),
                "templates": lambda: m.save_template(body),
                "templates/delete": lambda: m.delete_template(body),
                "templates/preview": lambda: m.preview_template(body),
                "pending/retry": lambda: m.retry_pending(body),
                "pending/ignore": lambda: m.ignore_pending(body),
                "pending/restore": lambda: m.restore_pending(body),
                "pending/retry_all": m.retry_all_pending,
                "alert/test": m.alert_test,
            }
            fn = table.get(route)
            if fn is None:
                self._json({"ok": False, "detail": "未找到该路由"}, 404)
                return
            self._json(fn())
        except Exception as exc:
            self._json({"ok": False, "detail": f"操作没有完成，请稍后再试（{exc}）"}, 500)


def main() -> None:
    parser = argparse.ArgumentParser(description="抖音消息搬运 2.0 界面本地预览（假数据）")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--dir", default=str(DEFAULT_STATIC), help="打包产物目录，默认 views/status")
    parser.add_argument("--empty", action="store_true", help="空数据预览：刚装好、还没登录抖音的样子")
    args = parser.parse_args()
    Handler.static_dir = Path(args.dir)
    Handler.mock = MockState(empty=args.empty)
    Handler.preview_mode = "empty" if args.empty else "fake"
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    label = "空数据" if args.empty else "假数据"
    print(f"本地预览（{label}）： http://{args.host}:{args.port}/  （Ctrl+C 退出）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

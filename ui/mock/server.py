"""界面本地预览服务器（假数据，不启动 AstrBot 也能看界面）。

用法（仓库根目录）：
    python ui/mock/server.py            # 先 npm run build 生成 views/status/
    python ui/mock/server.py --port 8765

它做三件事：
1. 把 views/status/ 的打包产物当静态页面提供（地址就是 http://127.0.0.1:8765/）；
2. 在 /api/plugin/page/bridge-sdk.js 提供一份「页面桥替身」，实现与 AstrBot 页面桥相同的
   apiGet / apiPost（页面代码不用区分是在 AstrBot 里还是在本地预览）；
3. 在 /api/mock/<接口路径> 提供假数据接口，字段与 docs/API-v2.md 完全一致，全部存在内存里，
   刷新页面就恢复初始状态，不会真的发任何 QQ / 抖音消息。
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import struct
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATIC = ROOT / "views" / "status"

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


# ----------------------------------------------------------------------
# 假数据
# ----------------------------------------------------------------------
def _now() -> float:
    return time.time()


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


def empty_state() -> dict:
    """空数据：刚装好插件、还没登录抖音、没有规则的样子（界面上全是真实文案和空状态）。"""
    return {
        "platforms": [
            {"id": "aiocqhttp", "name": "NapCat", "type": "aiocqhttp"},
            {"id": "qq_official", "name": "QQ 官方机器人", "type": "qq_official"},
        ],
        "account": {
            "state": "stopped",
            "nickname": "",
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
        "counters": {"received": 0, "forwarded": 0, "failed": 0, "recovered": 0},
        "queue": {"pending": 0, "failed": 0},
        "rules": [],
        "settings": {
            "rate_limit_per_target_per_min": 10,
            "rate_limit_global_per_min": 30,
            "dedupe_window_seconds": 86400,
            "retry_max_attempts": 3,
            "retry_backoff_seconds": [5, 30, 120],
            "recovery_enabled": True,
            "recovery_conversations": 50,
            "recovery_messages": 50,
            "max_message_length": 1000,
            "max_media_per_batch": 9,
            "log_level": "INFO",
            "alert_target": "",
        },
        "friends": [],
        "groups": [],
        "events": [],
        "logs": [],
        "qr": None,
        "qr_made_at": 0.0,
    }


def initial_state() -> dict:
    now = _now()
    return {
        "platforms": [
            {"id": "aiocqhttp", "name": "NapCat", "type": "aiocqhttp"},
            {"id": "qq_official", "name": "QQ 官方机器人", "type": "qq_official"},
        ],
        "account": {
            "state": "online",
            "nickname": "搬运小号",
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
        "counters": {"received": 342, "forwarded": 300, "failed": 1, "recovered": 12},
        "queue": {"pending": 0, "failed": 1},
        "rules": [
            {
                "id": "r1",
                "name": "阿明的私信 → 福利群",
                "enabled": True,
                "fallback": False,
                "match": {"sources": [{"kind": "private", "id": "1001"}], "types": ["video_card", "text"]},
                "targets": [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "987654321"}],
            },
            {
                "id": "r2",
                "name": "其它消息兜底",
                "enabled": True,
                "fallback": True,
                "match": {"sources": [], "types": []},
                "targets": [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "123456789"}],
            },
        ],
        "settings": {
            "rate_limit_per_target_per_min": 10,
            "rate_limit_global_per_min": 30,
            "dedupe_window_seconds": 86400,
            "retry_max_attempts": 3,
            "retry_backoff_seconds": [5, 30, 120],
            "recovery_enabled": True,
            "recovery_conversations": 50,
            "recovery_messages": 50,
            "max_message_length": 1000,
            "max_media_per_batch": 9,
            "log_level": "INFO",
            "alert_target": "",
        },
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
                "kind_text": "已转发",
                "ok": True,
                "summary": "消息已发到 NapCat · 群聊 · 987654321",
                "detail": {"message_id": "m-7", "route_id": "r1", "target": "aiocqhttp:GroupMessage:987654321", "attempts": 1},
            },
            {
                "ts": now - 42,
                "kind": "received",
                "kind_text": "收到",
                "ok": True,
                "summary": "收到 阿明 的 视频卡片，已加入发送队列（1 个目标）",
                "detail": {"message_id": "m-7", "kind": "video_card", "routes": ["r1"], "jobs": 1},
            },
            {
                "ts": now - 260,
                "kind": "failed",
                "kind_text": "发送失败",
                "ok": False,
                "summary": "发送失败（NapCat · 群聊 · 123456789）：对方群还没有拉机器人进群",
                "detail": {
                    "message_id": "m-6",
                    "route_id": "r2",
                    "target": "aiocqhttp:GroupMessage:123456789",
                    "attempts": 3,
                    "error": "对方群还没有拉机器人进群",
                },
            },
            {
                "ts": now - 900,
                "kind": "received",
                "kind_text": "收到",
                "ok": True,
                "summary": "收到 小鹿 的 文本，没有规则命中，未转发",
                "detail": {"message_id": "m-5", "kind": "text", "routes": [], "jobs": 0},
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
            {"ts": now - 42, "level": "INFO", "msg": "消息 m-7 已发到 NapCat · 群聊 · 987654321"},
            {"ts": now - 260, "level": "WARNING", "msg": "发送失败（NapCat · 群聊 · 123456789）：对方群还没有拉机器人进群，准备第 2 次重试"},
            {"ts": now - 270, "level": "WARNING", "msg": "发送失败（NapCat · 群聊 · 123456789）：对方群还没有拉机器人进群，准备第 3 次重试"},
            {"ts": now - 280, "level": "ERROR", "msg": "消息 m-6 重试 3 次仍未发出，已标记为发送失败"},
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
            return {
                "ok": True,
                "account": {
                    "state": acct["state"],
                    "state_text": texts.get(acct["state"], acct["state"]),
                    "nickname": acct["nickname"],
                    "avatar": "",
                    "last_error": acct["last_error"],
                    "mfa_waiting": acct["mfa_waiting"],
                    "mfa_mobile": acct["mfa_mobile"],
                },
                "receiver": recv,
                "queue": dict(s["queue"]),
                "counters": dict(s["counters"]),
            }

    def _tick(self) -> None:
        """预览用的小把戏：扫码 4 秒后自动「登录成功」。"""
        acct = self.state["account"]
        if acct["state"] == "logging_in" and acct["online_at"] and _now() >= acct["online_at"]:
            acct["state"] = "online"
            acct["nickname"] = acct["nickname"] or "搬运小号"
            acct["last_error"] = ""
            acct["mfa_waiting"] = False
            self.state["qr"] = None
            self.state["events"].insert(
                0,
                {
                    "ts": _now(),
                    "kind": "state",
                    "kind_text": "状态变化",
                    "ok": True,
                    "summary": "抖音账号「搬运小号」：在线",
                    "detail": {"state": "online", "state_text": "在线", "nickname": "搬运小号", "last_error": ""},
                },
            )
            self.state["logs"].insert(0, {"ts": _now(), "level": "INFO", "msg": "扫码登录成功，开始接收私信"})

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
        issues: list[str] = []
        seen: set[str] = set()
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
            if not str(r.get("name") or "").strip():
                issues.append(f"{label}：请填写规则名称")
            targets = r.get("targets")
            if not isinstance(targets, list) or not targets:
                issues.append(f"{label}：请至少填一个要发到的 QQ 群或私聊")
            else:
                for j, t in enumerate(targets):
                    if not isinstance(t, dict) or not str(t.get("adapter_id") or "") or not str(t.get("target_id") or ""):
                        issues.append(f"{label} 第 {j + 1} 个目标：平台或群号 / QQ 号没填完整")
        if issues:
            return {"ok": False, "detail": "规则没有保存，请检查下面的问题", "issues": issues}
        with self.lock:
            self.state["rules"] = copy.deepcopy(rules)
        return {"ok": True, "detail": f"已保存 {len(rules)} 条规则，立即生效", "issues": []}

    # ---- 设置 ----
    def save_settings(self, body: dict) -> dict:
        patch = body.get("settings")
        if not isinstance(patch, dict):
            return {"ok": False, "detail": "设置没有保存，请检查下面的问题", "issues": ["设置格式不正确"]}
        limits = {
            "rate_limit_per_target_per_min": (0, 600, "每个目标每分钟条数"),
            "rate_limit_global_per_min": (0, 6000, "全局每分钟条数"),
            "retry_max_attempts": (1, 10, "重试次数"),
            "recovery_conversations": (1, 500, "补拉检查的会话数"),
            "recovery_messages": (1, 500, "每个会话补拉的条数"),
            "max_message_length": (1, 10000, "单条最大字数"),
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
            if issues:
                return {"ok": False, "detail": "设置没有保存，请检查下面的问题", "issues": issues}
            known.update(copy.deepcopy(patch))
        return {"ok": True, "detail": "设置已保存并立即生效"}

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
        out = []
        for e in items:
            if kind and e["kind"] != kind:
                continue
            if ok in ("true", "false") and bool(e["ok"]) != (ok == "true"):
                continue
            if q and q not in e["summary"].lower():
                continue
            out.append(copy.deepcopy(e))
        return {"ok": True, "events": out[:limit]}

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
        raw = str(body.get("target") or "").strip()
        if not raw:
            return {"ok": False, "detail": "请告诉我要发到哪个 QQ 群或私聊"}
        parts = raw.split(":")
        if len(parts) != 3 or not parts[0] or not parts[2].isdigit():
            return {"ok": False, "detail": "目标格式不对：请填 QQ 群号，或写成「平台:群:群号」"}
        adapter, mtype, tid = parts
        kind = "群" if mtype.lower().startswith("group") else "私聊"
        name = "NapCat（QQ）" if adapter == "aiocqhttp" else adapter
        with self.lock:
            self.state["events"].insert(
                0,
                {
                    "ts": _now(),
                    "kind": "forwarded",
                    "kind_text": "已转发",
                    "ok": True,
                    "summary": f"测试消息已发到 {name} {kind} {tid}",
                    "detail": {"message_id": "test", "route_id": "", "target": raw, "attempts": 1},
                },
            )
        return {"ok": True, "detail": f"测试消息已发到 {name} {kind} {tid}，请到那边看看收到没有。"}

    def friends(self) -> dict:
        if self.empty and self.state["account"]["state"] != "online":
            return {"ok": False, "friends": [], "detail": "还没有登录抖音，登录后才能读取好友"}
        with self.lock:
            return {"ok": True, "friends": copy.deepcopy(self.state["friends"])}

    def groups(self) -> dict:
        if self.empty and self.state["account"]["state"] != "online":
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
            "report": {"migrated": False, "routes": 0, "targets": 0, "warnings": [], "dropped": []},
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
                "settings": lambda: m.save_settings(body),
                "recovery/run": m.recover,
                "test/send": lambda: m.test_send(body),
                "migrate/legacy": m.migrate,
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

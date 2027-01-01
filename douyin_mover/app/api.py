"""控制面接口（AstrBot Web API）：按 docs/API-v2.md 注册，路径前缀 = 插件名（douyin_dm_mover/）。

- 每个接口都是 async 函数，返回 dict（AstrBot 自动转成 JSON）；
- 统一返回：成功 { "ok": true, ... }，失败 { "ok": false, "detail": "中文说明" }；
- 可能阻塞的操作（扫码登录、补拉、读写抖音列表、退出登录、重连）放到线程里跑，不堵 AstrBot 事件循环；
- 读查询参数兼容新旧 AstrBot：新版 `request.query`，旧版 `request.args`；
- 接口内任何异常都只记日志并返回中文提示，不把异常抛给 AstrBot；
- 规则与设置的保存同时接受 POST 和 PUT：AstrBot 插件页面的页面桥只支持 GET/POST（POST 带 JSON 请求体）。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger("douyin_mover.api")

__all__ = ["API_PREFIX", "ROUTE_TABLE", "register_api"]

API_PREFIX = "douyin_dm_mover/"

# (路由, 方法列表, 处理函数名, 说明)
ROUTE_TABLE: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    ("status", ("GET",), "get_status", "查看搬运状态"),
    ("account/qrcode", ("POST",), "post_account_qrcode", "获取登录二维码"),
    ("account/login", ("POST",), "post_account_login", "提交登录验证码"),
    ("account/logout", ("POST",), "post_account_logout", "退出抖音登录"),
    ("account/reconnect", ("POST",), "post_account_reconnect", "重新连接抖音"),
    ("rules", ("GET",), "get_rules", "读取搬运规则"),
    ("rules", ("POST", "PUT"), "put_rules", "保存搬运规则"),
    ("settings", ("GET",), "get_settings", "读取设置"),
    ("settings", ("POST", "PUT"), "put_settings", "保存设置"),
    ("activity", ("GET",), "get_activity", "查看最近搬运记录"),
    ("logs", ("GET",), "get_logs", "查看最近运行日志"),
    ("recovery/run", ("POST",), "post_recovery_run", "立即补拉"),
    ("test/send", ("POST",), "post_test_send", "发送一条测试消息"),
    ("friends", ("GET",), "get_friends", "读取抖音好友列表"),
    ("groups", ("GET",), "get_groups", "读取抖音群聊列表"),
    ("platforms", ("GET",), "get_platforms", "读取可用的 QQ 平台"),
    ("migrate/legacy", ("POST",), "post_migrate_legacy", "重新转换旧版数据"),
)

_BAD_RESULT = {"ok": False, "detail": "操作没有完成，请稍后再试"}


def register_api(context: Any, service: Any) -> dict[str, Any]:
    """把全部控制面接口注册到 AstrBot；返回 {处理函数名: 函数}（测试用）。"""
    handlers = _build_handlers(service)
    for route, methods, name, desc in ROUTE_TABLE:
        handler = handlers[name]
        context.register_web_api(f"{API_PREFIX}{route}", handler, list(methods), desc)
    return handlers


# ----------------------------------------------------------------------
# 处理函数
# ----------------------------------------------------------------------
def _build_handlers(service: Any) -> dict[str, Any]:
    async def get_status() -> dict[str, Any]:
        return _safe(service.status)

    async def post_account_qrcode() -> dict[str, Any]:
        return await _call(lambda: service.request_qr())

    async def post_account_login() -> dict[str, Any]:
        body = await _json_body()
        return await _call(lambda: service.submit_login(body.get("code", "")))

    async def post_account_logout() -> dict[str, Any]:
        return await _call(lambda: service.logout())

    async def post_account_reconnect() -> dict[str, Any]:
        return await _call(lambda: service.reconnect())

    async def get_rules() -> dict[str, Any]:
        return _safe(service.rules)

    async def put_rules() -> dict[str, Any]:
        body = await _json_body()
        return _safe(lambda: service.save_rules(body.get("rules")))

    async def get_settings() -> dict[str, Any]:
        return _safe(service.settings)

    async def put_settings() -> dict[str, Any]:
        body = await _json_body()
        return _safe(lambda: service.save_settings(body.get("settings")))

    async def get_activity() -> dict[str, Any]:
        query = _query()
        return _safe(
            lambda: service.activity_list(
                kind=query.get("kind"),
                ok=query.get("ok"),
                q=query.get("q"),
                limit=query.get("limit", "100"),
            )
        )

    async def get_logs() -> dict[str, Any]:
        query = _query()
        return _safe(
            lambda: service.log_lines(
                level=query.get("level"),
                q=query.get("q"),
                limit=query.get("limit", "200"),
            )
        )

    async def post_recovery_run() -> dict[str, Any]:
        return await _call(lambda: service.recover_now())

    async def post_test_send() -> dict[str, Any]:
        body = await _json_body()
        target = body.get("target", "")
        try:
            ok, detail = await asyncio.to_thread(service.send_test, target)
        except Exception:
            logger.exception("[douyin_mover] 控制台接口处理失败")
            return dict(_BAD_RESULT)
        return {"ok": bool(ok), "detail": str(detail or "")}

    async def get_friends() -> dict[str, Any]:
        return await _call(lambda: service.friends())

    async def get_groups() -> dict[str, Any]:
        return await _call(lambda: service.groups())

    async def get_platforms() -> dict[str, Any]:
        return _safe(service.platforms)

    async def post_migrate_legacy() -> dict[str, Any]:
        return await _call(lambda: service.migrate_legacy())

    return {
        "get_status": get_status,
        "post_account_qrcode": post_account_qrcode,
        "post_account_login": post_account_login,
        "post_account_logout": post_account_logout,
        "post_account_reconnect": post_account_reconnect,
        "get_rules": get_rules,
        "put_rules": put_rules,
        "get_settings": get_settings,
        "put_settings": put_settings,
        "get_activity": get_activity,
        "get_logs": get_logs,
        "post_recovery_run": post_recovery_run,
        "post_test_send": post_test_send,
        "get_friends": get_friends,
        "get_groups": get_groups,
        "get_platforms": get_platforms,
        "post_migrate_legacy": post_migrate_legacy,
    }


# ----------------------------------------------------------------------
# 调用与请求读取
# ----------------------------------------------------------------------
def _safe(fn: Any) -> dict[str, Any]:
    try:
        result = fn()
    except Exception:
        logger.exception("[douyin_mover] 控制台接口处理失败")
        return dict(_BAD_RESULT)
    return result if isinstance(result, dict) else dict(_BAD_RESULT)


async def _call(fn: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        result = await asyncio.to_thread(fn, *args, **kwargs)
    except Exception:
        logger.exception("[douyin_mover] 控制台接口处理失败")
        return dict(_BAD_RESULT)
    return result if isinstance(result, dict) else dict(_BAD_RESULT)


def _web_request() -> Any:
    try:
        from astrbot.api.web import request as req
    except Exception:  # noqa: BLE001 - 脱机环境没有 AstrBot 时当作没有参数
        return None
    return req


def _query() -> dict[str, str]:
    """读取 URL 查询参数（兼容新版 request.query 与旧版 request.args）。"""
    req = _web_request()
    if req is None:
        return {}
    for attr in ("query", "args"):
        source = getattr(req, attr, None)
        if source is None:
            continue
        try:
            pairs = source.items() if hasattr(source, "items") else [(k, source.get(k)) for k in source]
            return {str(k): "" if v is None else str(v) for k, v in pairs}
        except Exception:
            logger.debug("[douyin_mover] 读取查询参数失败，按没传处理", exc_info=True)
            return {}
    return {}


async def _json_body() -> dict[str, Any]:
    req = _web_request()
    if req is None:
        return {}
    try:
        data = await req.json(default={})
    except Exception:  # noqa: BLE001 - 请求体不是 JSON 时按空处理（交给校验报中文问题）
        return {}
    return data if isinstance(data, dict) else {}

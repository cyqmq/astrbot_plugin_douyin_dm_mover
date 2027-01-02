"""控制面接口（AstrBot Web API）：按 docs/API-v2.md 注册，路径前缀 = 插件名（douyin_dm_mover/）。

- 每个接口都是 async 函数，返回 dict（AstrBot 自动转成 JSON）；
- 统一返回：成功 { "ok": true, ... }，失败 { "ok": false, "detail": "中文说明" }；
- 可能阻塞的操作（扫码登录、补拉、读写抖音列表、退出登录、重连、测试发送）放到线程里跑，不堵 AstrBot 事件循环；
- 读查询参数兼容新旧 AstrBot：新版 `request.query`，旧版 `request.args`；
- 接口内任何异常都只记日志并返回中文提示，不把异常抛给 AstrBot；
- 规则 / 设置 / 目标 / 模板的保存同时接受 POST 和 PUT：AstrBot 插件页面的页面桥只支持 GET/POST（POST 带 JSON 请求体）。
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
    ("rules", ("POST", "PUT"), "put_rules", "保存搬运规则（整体替换）"),
    ("rules/save", ("POST", "PUT"), "post_rule_save", "新建或修改一条搬运规则"),
    ("rules/delete", ("POST",), "post_rule_delete", "删除搬运规则"),
    ("rules/reorder", ("POST",), "post_rule_reorder", "调整搬运规则顺序"),
    ("rules/test", ("POST",), "post_rule_test", "给规则的目标发测试消息"),
    ("targets", ("GET",), "get_targets", "读取 QQ 目标"),
    ("targets", ("POST", "PUT"), "put_target", "保存 QQ 目标"),
    ("targets/delete", ("POST",), "post_target_delete", "删除 QQ 目标"),
    ("targets/test", ("POST",), "post_target_test", "测试发送到 QQ 目标"),
    ("templates", ("GET",), "get_templates", "读取消息模板"),
    ("templates", ("POST", "PUT"), "put_template", "保存消息模板"),
    ("templates/delete", ("POST",), "post_template_delete", "删除消息模板"),
    ("templates/preview", ("POST",), "post_template_preview", "预览消息模板"),
    ("pending", ("GET",), "get_pending", "查看待处理事项"),
    ("pending/retry", ("POST",), "post_pending_retry", "立即重试失败的发送"),
    ("pending/ignore", ("POST",), "post_pending_ignore", "忽略待处理事项"),
    ("pending/restore", ("POST",), "post_pending_restore", "撤销忽略待处理事项"),
    ("pending/retry_all", ("POST",), "post_pending_retry_all", "批量重试失败的发送"),
    ("metrics", ("GET",), "get_metrics", "查看转发指标"),
    ("settings", ("GET",), "get_settings", "读取设置"),
    ("settings", ("POST", "PUT"), "put_settings", "保存设置"),
    ("activity", ("GET",), "get_activity", "查看最近搬运记录"),
    ("logs", ("GET",), "get_logs", "查看最近运行日志"),
    ("recovery/run", ("POST",), "post_recovery_run", "立即补拉"),
    ("test/send", ("POST",), "post_test_send", "发送一条测试消息"),
    ("alert/test", ("POST",), "post_alert_test", "发送一条测试告警"),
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
        return _safe(lambda: service.save_rules(body.get("rules"), mode=str(body.get("mode") or "enable")))

    async def post_rule_save() -> dict[str, Any]:
        body = await _json_body()
        raw = body.get("rule") if isinstance(body.get("rule"), dict) else body
        return _safe(lambda: service.save_rule(raw, mode=str(body.get("mode") or "enable")))

    async def post_rule_delete() -> dict[str, Any]:
        body = await _json_body()
        return _safe(lambda: service.delete_rule(body.get("id") or body.get("rule_id")))

    async def post_rule_reorder() -> dict[str, Any]:
        body = await _json_body()
        ids = body.get("ids") if body.get("ids") is not None else body.get("order")
        return _safe(lambda: service.reorder_rules(ids))

    async def post_rule_test() -> dict[str, Any]:
        body = await _json_body()
        return await _call(
            lambda: service.test_rule(body.get("id") or body.get("rule_id"), body.get("target_id") or "")
        )

    async def get_targets() -> dict[str, Any]:
        return _safe(service.targets)

    async def put_target() -> dict[str, Any]:
        body = await _json_body()
        raw = body.get("target") if isinstance(body.get("target"), dict) else body
        return _safe(lambda: service.save_target(raw))

    async def post_target_delete() -> dict[str, Any]:
        body = await _json_body()
        return _safe(lambda: service.delete_target(body.get("id") or body.get("target_id")))

    async def post_target_test() -> dict[str, Any]:
        body = await _json_body()
        return await _call(lambda: service.test_target(body.get("id") or body.get("target_id")))

    async def get_templates() -> dict[str, Any]:
        return _safe(service.templates)

    async def put_template() -> dict[str, Any]:
        body = await _json_body()
        raw = body.get("template") if isinstance(body.get("template"), dict) else body
        return _safe(lambda: service.save_template(raw))

    async def post_template_delete() -> dict[str, Any]:
        body = await _json_body()
        return _safe(lambda: service.delete_template(body.get("id") or body.get("template_id")))

    async def post_template_preview() -> dict[str, Any]:
        body = await _json_body()
        raw = body.get("template") if isinstance(body.get("template"), dict) else body
        return _safe(lambda: service.preview_template(raw, sample=body.get("sample")))

    async def get_pending() -> dict[str, Any]:
        return _safe(service.pending)

    async def post_pending_retry() -> dict[str, Any]:
        body = await _json_body()
        return _safe(lambda: service.retry_pending(body.get("id")))

    async def post_pending_ignore() -> dict[str, Any]:
        body = await _json_body()
        return _safe(lambda: service.ignore_pending(body.get("id")))

    async def post_pending_restore() -> dict[str, Any]:
        body = await _json_body()
        return _safe(lambda: service.restore_pending(body.get("id")))

    async def post_pending_retry_all() -> dict[str, Any]:
        return _safe(service.retry_all_pending)

    async def get_metrics() -> dict[str, Any]:
        return _safe(service.metrics)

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
        target_id = str(body.get("target_id") or body.get("id") or "")
        try:
            ok, detail = await asyncio.to_thread(service.send_test, target, target_id=target_id)
        except Exception:
            logger.exception("[douyin_mover] 控制台接口处理失败")
            return dict(_BAD_RESULT)
        return {"ok": bool(ok), "detail": str(detail or "")}

    async def post_alert_test() -> dict[str, Any]:
        return await _call(lambda: service.test_alert())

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
        "post_rule_save": post_rule_save,
        "post_rule_delete": post_rule_delete,
        "post_rule_reorder": post_rule_reorder,
        "post_rule_test": post_rule_test,
        "get_targets": get_targets,
        "put_target": put_target,
        "post_target_delete": post_target_delete,
        "post_target_test": post_target_test,
        "get_templates": get_templates,
        "put_template": put_template,
        "post_template_delete": post_template_delete,
        "post_template_preview": post_template_preview,
        "get_pending": get_pending,
        "post_pending_retry": post_pending_retry,
        "post_pending_ignore": post_pending_ignore,
        "post_pending_restore": post_pending_restore,
        "post_pending_retry_all": post_pending_retry_all,
        "get_metrics": get_metrics,
        "get_settings": get_settings,
        "put_settings": put_settings,
        "get_activity": get_activity,
        "get_logs": get_logs,
        "post_recovery_run": post_recovery_run,
        "post_test_send": post_test_send,
        "post_alert_test": post_alert_test,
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

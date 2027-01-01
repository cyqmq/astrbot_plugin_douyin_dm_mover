"""Dashboard API：核心生命周期、路由注册与基础观测接口。"""
from __future__ import annotations

import asyncio
import time

from dyf_core.logs import LogRing

from .helpers import _qr_data_url


class CoreMixin:
    def __init__(self, context, gateway, forward_manager, logring: LogRing | None = None, config_obj=None):
        self.context = context
        self.gateway = gateway
        self.fm = forward_manager
        self.logring = logring or LogRing()
        self._config_obj = config_obj
        self._last_refresh_ts = 0.0

    def register(self) -> None:
        reg = self.context.register_web_api
        reg("douyin_dm_mover/status", self.status, ["GET"], "dyf 连接状态")
        reg("douyin_dm_mover/receiver", self.receiver_status, ["GET"], "dyf 接收器状态（Frontier/补拉）")
        reg("douyin_dm_mover/recovery", self.trigger_recovery, ["POST"], "dyf 手动触发断线补拉")
        reg("douyin_dm_mover/senders", self.senders, ["GET"], "dyf 最近发石者")
        reg("douyin_dm_mover/records", self.records, ["GET"], "dyf 最近搬运记录")
        reg("douyin_dm_mover/qrcode", self.qrcode, ["GET"], "dyf 登录二维码")
        reg("douyin_dm_mover/qrcode/refresh", self.qrcode_refresh, ["POST"], "dyf 刷新登录二维码")
        reg("douyin_dm_mover/login", self.login, ["POST"], "dyf 开始登录")
        reg("douyin_dm_mover/logout", self.logout, ["POST"], "dyf 登出")
        reg("douyin_dm_mover/records/clear", self.clear_records, ["POST"], "dyf 清空搬运记录")
        reg("douyin_dm_mover/logs", self.logs, ["GET"], "dyf 运行日志")
        reg("douyin_dm_mover/logs/clear", self.clear_logs, ["POST"], "dyf 清空日志")
        reg("douyin_dm_mover/reload", self.reload_plugin, ["POST"], "dyf 重载插件（刷新深层代码）")
        reg("douyin_dm_mover/mfa", self.submit_mfa, ["POST"], "dyf 提交短信验证码")
        reg("douyin_dm_mover/config/get", self.config_get, ["GET"], "dyf 读取配置 + schema")
        reg("douyin_dm_mover/config/set", self.config_set, ["POST"], "dyf 保存配置")
        reg("douyin_dm_mover/profile", self.profile, ["GET"], "dyf 账户昵称/头像")
        reg("douyin_dm_mover/friends", self.friends, ["GET"], "dyf 好友列表（familiar-list）")
        reg("douyin_dm_mover/groups", self.groups, ["GET"], "dyf 机器人可访问群列表（目标平台）")
        reg("douyin_dm_mover/source_groups", self.source_groups, ["GET"], "dyf 抖音源群列表（conversation/list cmd=2006）")
        reg("douyin_dm_mover/umos", self.umos, ["GET"], "dyf 已记录会话 UMO 列表")
        reg("douyin_dm_mover/follow", self.follow, ["POST"], "dyf 回关/取关好友")
        reg("douyin_dm_mover/import_cookies", self.import_cookies, ["POST"], "dyf 手动导入 www 网页登录 Cookie（建 BDTicket）")
        reg("douyin_dm_mover/groups", self.groups, ["GET"], "dyf 可发送群列表（AstrBot get_group_list）")
        reg("douyin_dm_mover/platforms", self.platforms, ["GET"], "dyf 已加载平台实例列表")
        reg("douyin_dm_mover/templates/get", self.templates_get, ["GET"], "dyf 读取推送模板")
        reg("douyin_dm_mover/templates/set", self.templates_set, ["POST"], "dyf 保存推送模板（含校验）")
        reg("douyin_dm_mover/render", self.render, ["POST"], "dyf 积木渲染预览（同源）")
        reg("douyin_dm_mover/messages/draft", self.draft_get, ["GET"], "dyf 读取消息草稿")
        reg("douyin_dm_mover/messages/draft", self.draft_set, ["POST"], "dyf 保存消息草稿")
        reg("douyin_dm_mover/messages/publish", self.publish, ["POST"], "dyf 发布草稿（渲染+发送）")

    async def reload_plugin(self):
        """后台重载本插件：终止当前实例并重新加载，使深层代码（dyf_gateway 等）生效。"""
        sm = getattr(self.context, "_star_manager", None)
        if sm is None:
            return {"ok": False, "detail": "未找到 AstrBot 插件管理器，无法重载"}
        asyncio.create_task(self._do_reload(sm))
        return {"ok": True, "detail": "正在重载插件，稍候生效"}

    async def _do_reload(self, sm) -> None:
        try:
            result = await asyncio.wait_for(
                sm.reload("astrbot_plugin_douyin_dm_mover"), timeout=30
            )
            ok = result[0] if isinstance(result, tuple) else bool(result)
            err = result[1] if isinstance(result, tuple) else None
            if not ok:
                from astrbot.api import logger

                err_s = str(err or "")
                # AstrBot 会把所有 failed 插件信息聚合进 error_message；
                # 只关注本插件，避免 LogDeck/Token 的失败文案串进浮窗
                if "douyin_dm_mover" in err_s:
                    logger.error(f"[dyf] 插件重载失败: {err_s}")
                else:
                    logger.warning(
                        f"[dyf] 重载完成；其它插件加载失败与本插件无关: {err_s}"
                    )
            self._log_config_diagnose("重载后")
        except TimeoutError:
            from astrbot.api import logger

            logger.error(
                "[dyf] 插件重载超时(30s)，可能卡在 terminate/load，请检查 AstrBot 日志"
            )
        except Exception as e:
            from astrbot.api import logger

            logger.error(f"[dyf] 插件重载异常: {e}")

    async def status(self):
        fm = self.fm
        cfg = fm.config
        sources = cfg.get("sources") or {}
        src = sources.get("douyin", {}) if isinstance(sources, dict) else {}
        if not isinstance(src, dict):
            src = {}
        receiver = getattr(self.gateway, "receiver_status", None)
        if not isinstance(receiver, dict):
            receiver = {}
        sync = receiver.get("sync") if isinstance(receiver.get("sync"), dict) else {}
        return {
            "auth_state": self.gateway.auth_state.value,
            "login_in_progress": bool(getattr(self.gateway, "login_in_progress", False)),
            "mfa_waiting": bool(getattr(self.gateway, "mfa_waiting", False)),
            "mfa_mobile": str(getattr(self.gateway, "mfa_mobile", "") or ""),
            "self_uid": self.gateway.self_uid,
            "gateway_mode": str(cfg.get("gateway_mode") or "inprocess"),
            "douyin_enabled": bool(src.get("enabled", True)),
            "routes": len(fm.router.routes),
            "default_target_group": str(fm.default_target_group or ""),
            "dedup": bool(fm.dedup_enabled),
            "rate_limit_global": bool(cfg.get("rate_limit_global_enabled", True)),
            "retry_enabled": bool(cfg.get("retry_enabled", True)),
            "failed_cache": len(fm.cache.get_failed()),
            "alert_target": str(cfg.get("alert_target", "") or ""),
            "mfa_mode": str(cfg.get("mfa_mode") or "auto_sms"),
            "login_backend": str(cfg.get("login_backend") or "alemonjs"),
            "login_backend_active": str(getattr(self.gateway, "_login_backend", "") or ""),
            "senders_count": len(fm.tracker.senders()),
            "records_count": len(fm.tracker.records()),
            # ---- Desktop Frontier 接收器 / 断线补拉 ----
            "receiver": receiver,
            "receiver_protocol": str(receiver.get("protocol") or "desktop_frontier"),
            "receiver_state": str(receiver.get("state") or "idle"),
            "receiver_connected": bool(receiver.get("connected")),
            "recovery": sync,
        }

    async def receiver_status(self):
        receiver = getattr(self.gateway, "receiver_status", None)
        if not isinstance(receiver, dict):
            receiver = {}
        return {"ok": True, "receiver": receiver}

    async def trigger_recovery(self):
        fn = getattr(self.gateway, "trigger_recovery", None)
        if fn is None:
            return {"ok": False, "detail": "当前网关不支持手动补拉"}
        try:
            res = fn()
            if asyncio.iscoroutine(res):
                res = await res
            return res if isinstance(res, dict) else {"ok": True, "detail": str(res)}
        except Exception as e:
            return {"ok": False, "detail": f"补拉失败: {e}"}

    async def senders(self):
        return {"senders": self.fm.tracker.senders()}

    async def records(self):
        return {"records": self.fm.tracker.records()}

    async def qrcode(self):
        content = self.gateway.last_qr_content
        if not content:
            return {"qr": None, "detail": "尚未生成二维码，请点击「刷新登录二维码」"}
        if content.startswith("data:image"):
            return {"qr": content, "detail": "ok"}
        return {"qr": _qr_data_url(content), "detail": "ok"}

    async def qrcode_refresh(self):
        now = time.time()
        if now - self._last_refresh_ts < 2:
            return {"ok": False, "detail": "请求过于频繁，请稍候"}
        self._last_refresh_ts = now
        self._kick_login()
        return {"ok": True, "detail": "已触发登录，二维码稍后出现"}

    async def clear_records(self):
        self.fm.tracker.clear()
        return {"ok": True, "detail": "已清空"}

    async def logs(self):
        return {"logs": self.logring.entries()}

    async def clear_logs(self):
        self.logring.clear()
        return {"ok": True, "detail": "已清空"}

    def _kick_login(self) -> None:
        """后台启动扫码登录，不阻塞请求；二维码经 qrcode 接口轮询获取。"""
        timeout = int(self.fm.config.get("login_timeout", 300))
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        # 刷新：取消当前登录任务，重新触发（否则 _logging_in=True 时 gateway.login 直接返回，不生成新码）
        old = getattr(self, "_login_task", None)
        if old is not None and not old.done():
            old.cancel()
        self._login_task = asyncio.create_task(self.gateway.login(timeout))

"""抖音私信 → QQ 搬运插件 2.0：AstrBot 入口（生命周期、命令）。

业务都在 douyin_mover/ 包里（core 纯领域 / douyin 抖音适配 / delivery 投递 / app 应用装配）。
本文件只做三件事：重载时清掉旧模块缓存、把 2.0 服务装配起来、注册 /dyf 命令。
"""

from __future__ import annotations

import asyncio
import os
import sys

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, register

_PLUGIN_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_ROOT in sys.path:
    sys.path.remove(_PLUGIN_ROOT)
sys.path.insert(0, _PLUGIN_ROOT)

# 重载兜底：AstrBot 重载插件只清理 data.plugins.<目录>.* 前缀，清不到本插件的裸名包
# douyin_mover；只在 AstrBot 真正加载本插件（模块路径带插件目录名）时清理，
# 测试里 import main 不受影响。
_PLUGIN_MODULE_PREFIX = "astrbot_plugin_douyin_dm_mover"
if __name__ != "main" and (_PLUGIN_MODULE_PREFIX in __name__ or __name__.startswith("data.plugins.")):
    for _key in list(sys.modules):
        if _key == "douyin_mover" or _key.startswith("douyin_mover."):
            sys.modules.pop(_key, None)

from douyin_mover.app import plugin as plugin_runtime
from douyin_mover.app.api import register_api

_PLUGIN_VERSION = plugin_runtime.plugin_version(_PLUGIN_ROOT)


@register(
    "astrbot_plugin_douyin_dm_mover",
    "cyqmq",
    "把抖音账号收到的私信和群消息自动搬到 QQ 群或私聊。",
    _PLUGIN_VERSION,
    "https://github.com/cyqmq/astrbot_plugin_douyin_dm_mover",
)
class DouyinMoverPlugin(Star):
    """抖音私信 → QQ 搬运（2.0）。"""

    def __init__(self, context: Context, config: AstrBotConfig = None):
        super().__init__(context)
        self._config = dict(config or {})
        self._service = None

    # ---- 生命周期 ----
    async def initialize(self) -> None:
        try:
            loop = asyncio.get_running_loop()
            submit = plugin_runtime.make_submitter(loop)
            self._service = plugin_runtime.build_service(
                self.context,
                self._config,
                submit=submit,
                plugin_dir=_PLUGIN_ROOT,
            )
            register_api(self.context, self._service)
            self._service.start()
        except Exception as exc:
            logger.error(f"[douyin_mover] 插件启动失败：{exc}")
            service, self._service = self._service, None
            if service is not None:
                try:
                    service.stop()
                except Exception:  # noqa: S110 - 启动失败后的清理，不能再抛异常
                    pass

    async def terminate(self) -> None:
        service, self._service = self._service, None
        if service is not None:
            try:
                service.stop()
            except Exception as exc:
                logger.warning(f"[douyin_mover] 停止插件异常：{exc}")

    # ---- 命令 ----
    @filter.command_group("dyf")
    def dyf_group(self):
        """抖音消息搬运：查看状态、登录、发送测试消息、立即补拉"""

    @dyf_group.command("status")
    async def dyf_status(self, event: AstrMessageEvent):
        """查看搬运状态"""
        event.stop_event()
        event.should_call_llm(False)
        text = await asyncio.to_thread(plugin_runtime.status_text, self._service)
        yield event.plain_result(text).stop_event()

    @dyf_group.command("login")
    async def dyf_login(self, event: AstrMessageEvent):
        """扫码登录抖音"""
        event.stop_event()
        event.should_call_llm(False)
        text, image_b64 = await asyncio.to_thread(plugin_runtime.login_text, self._service)
        if image_b64:
            from astrbot.api.message_components import Image, Plain

            yield event.chain_result([Plain(text), Image.fromBase64(image_b64)]).stop_event()
        else:
            yield event.plain_result(text).stop_event()

    @dyf_group.command("code")
    async def dyf_code(self, event: AstrMessageEvent, code: str = ""):
        """提交短信验证码：/dyf code 123456"""
        event.stop_event()
        event.should_call_llm(False)
        text = await asyncio.to_thread(plugin_runtime.submit_code_text, self._service, code)
        yield event.plain_result(text).stop_event()

    @dyf_group.command("logout")
    async def dyf_logout(self, event: AstrMessageEvent):
        """退出抖音登录"""
        event.stop_event()
        event.should_call_llm(False)
        text = await asyncio.to_thread(plugin_runtime.logout_text, self._service)
        yield event.plain_result(text).stop_event()

    @dyf_group.command("reconnect")
    async def dyf_reconnect(self, event: AstrMessageEvent):
        """重新连接抖音（不用重载插件）"""
        event.stop_event()
        event.should_call_llm(False)
        text = await asyncio.to_thread(plugin_runtime.reconnect_text, self._service)
        yield event.plain_result(text).stop_event()

    @dyf_group.command("test")
    async def dyf_test(self, event: AstrMessageEvent, target: str = ""):
        """发送一条测试消息：/dyf test 群号"""
        event.stop_event()
        event.should_call_llm(False)
        text = await asyncio.to_thread(plugin_runtime.test_text, self._service, target)
        yield event.plain_result(text).stop_event()

    @dyf_group.command("recover")
    async def dyf_recover(self, event: AstrMessageEvent):
        """立即补拉一次（只记录，不转发）"""
        event.stop_event()
        event.should_call_llm(False)
        text = await asyncio.to_thread(plugin_runtime.recover_text, self._service)
        yield event.plain_result(text).stop_event()

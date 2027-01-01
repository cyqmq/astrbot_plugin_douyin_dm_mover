"""测试公共工具：astrbot 桩模块、FakeContext/FakeGateway、消息与配置工厂。

本模块不依赖真实 AstrBot：导入时即把最小 astrbot.* 桩写入 sys.modules，
供 dyf_core / dyf_gateway 在脱机环境（CI 无 AstrBot）下导入与测试。
"""
from __future__ import annotations

import enum
import logging
import sys
import tempfile
import types
from typing import ClassVar


# ---------------------------------------------------------------------------
# astrbot 桩
# ---------------------------------------------------------------------------
def _install_astrbot_stubs() -> None:
    if getattr(sys.modules.get("astrbot"), "_dyf_stub", False):
        return

    astrbot = types.ModuleType("astrbot")
    astrbot.__path__ = []
    astrbot._dyf_stub = True

    api = types.ModuleType("astrbot.api")
    api.__path__ = []
    stub_logger = logging.getLogger("astrbot.stub")
    stub_logger.addHandler(logging.NullHandler())
    stub_logger.propagate = False
    api.logger = stub_logger
    api.AstrBotConfig = dict

    event = types.ModuleType("astrbot.api.event")

    class MessageChain:
        def __init__(self, chain=None):
            self.chain = list(chain or [])
            self._use_markdown = False

        def use_markdown(self, value: bool = True):
            self._use_markdown = bool(value)
            return self

        def __repr__(self):
            return f"MessageChain({self.chain!r})"

    class AstrMessageEvent:
        pass

    class _Filter:
        def command_group(self, name):
            def deco(fn):
                fn.__dyf_command_group__ = name
                fn.command = lambda _n: (lambda f: f)
                return fn

            return deco

        def command(self, name):
            def deco(fn):
                fn.__dyf_command__ = name
                return fn

            return deco

    event.MessageChain = MessageChain
    event.AstrMessageEvent = AstrMessageEvent
    event.filter = _Filter()

    mc = types.ModuleType("astrbot.api.message_components")

    class Plain:
        def __init__(self, text: str = ""):
            self.text = text

        def __repr__(self):
            return f"Plain({self.text!r})"

    class Image:
        def __init__(self, file: str = ""):
            self.file = file

        @classmethod
        def fromURL(cls, url: str):
            return cls(file=str(url))

        @classmethod
        def fromBase64(cls, b64: str):
            return cls(file=f"base64://{b64}")

        @classmethod
        def fromFileSystem(cls, path: str):
            return cls(file=str(path))

        def __repr__(self):
            return f"Image({self.file[:32]!r})"

    class Video:
        def __init__(self, file: str = ""):
            self.file = file

        @classmethod
        def fromURL(cls, url: str):
            return cls(file=str(url))

        @classmethod
        def fromFileSystem(cls, path: str):
            return cls(file=str(path))

        def __repr__(self):
            return f"Video({self.file[:32]!r})"

    class _Style(enum.Enum):
        PRIMARY = "primary"
        DEFAULT = "default"
        SUCCESS = "success"
        DANGER = "danger"

    class _UrlAction:
        def __init__(self, url: str = ""):
            self.url = url

    class Button:
        Style = _Style
        UrlAction = _UrlAction

        def __init__(self, id="", label="", action=None, style=None, **kwargs):
            self.id = id
            self.label = label
            self.action = action
            self.style = style

    class ActionRow:
        def __init__(self, buttons=None, fallback_text: str = ""):
            self.buttons = list(buttons or [])
            self.fallback_text = fallback_text

    mc.Plain = Plain
    mc.Image = Image
    mc.Video = Video
    mc.Button = Button
    mc.ActionRow = ActionRow

    star = types.ModuleType("astrbot.api.star")

    class Context:
        def __init__(self, *args, **kwargs):
            self.sent = []
            self.api_routes = {}

        async def send_message(self, origin, chain):
            self.sent.append((origin, chain))

        def register_web_api(self, route, handler, methods, desc=""):
            for m in methods:
                self.api_routes[(route, m)] = handler

    class Star:
        def __init__(self, context=None, *args, **kwargs):
            self.context = context

    def register(*args, **kwargs):
        def deco(cls):
            cls.__dyf_register_args__ = args
            return cls

        return deco

    star.Context = Context
    star.Star = Star
    star.register = register

    web = types.ModuleType("astrbot.api.web")

    class _WebRequest:
        args: ClassVar[dict] = {}

        async def json(self, default=None):
            return {} if default is None else default

    web.request = _WebRequest()

    core = types.ModuleType("astrbot.core")
    core.__path__ = []
    utils = types.ModuleType("astrbot.core.utils")
    utils.__path__ = []
    astrbot_path = types.ModuleType("astrbot.core.utils.astrbot_path")
    astrbot_path.get_astrbot_data_path = lambda: tempfile.gettempdir()

    api.event = event
    api.message_components = mc
    api.star = star
    api.web = web
    astrbot.api = api
    astrbot.core = core
    core.utils = utils
    utils.astrbot_path = astrbot_path

    sys.modules.update(
        {
            "astrbot": astrbot,
            "astrbot.api": api,
            "astrbot.api.event": event,
            "astrbot.api.message_components": mc,
            "astrbot.api.star": star,
            "astrbot.api.web": web,
            "astrbot.core": core,
            "astrbot.core.utils": utils,
            "astrbot.core.utils.astrbot_path": astrbot_path,
        }
    )


_install_astrbot_stubs()

from astrbot.api.event import MessageChain
from astrbot.api.message_components import ActionRow, Button, Image, Plain, Video

from dyf_core.model import AuthState, InboundMessage, MessageType


# ---------------------------------------------------------------------------
# 假对象
# ---------------------------------------------------------------------------
class FakeContext:
    """模拟 AstrBot Context：记录 send_message 调用，可注入发送失败。"""

    def __init__(self):
        self.sent: list[tuple[str, MessageChain]] = []
        self.api_routes: dict[tuple[str, str], object] = {}
        self.fail_targets: set[str] = set()
        self.failures_left: dict[str, int] = {}
        self._star_manager = None

    async def send_message(self, origin, chain):
        left = self.failures_left.get(origin, 0)
        if origin in self.fail_targets or left > 0:
            if left > 0:
                self.failures_left[origin] = left - 1
            raise RuntimeError(f"send failed: {origin}")
        self.sent.append((origin, chain))

    def register_web_api(self, route, handler, methods, desc=""):
        for m in methods:
            self.api_routes[(route, m)] = handler


class FakeGateway:
    """最小 MessageGateway 实现，供 Dashboard/Listener 测试使用。"""

    def __init__(self):
        self.auth_state = AuthState.OK
        self.self_uid = 10001
        self.login_in_progress = False
        self.last_qr_content = None
        self._login_backend = "alemonjs"
        self.started = False
        self.stopped = False
        self.login_calls: list[int] = []
        self.mfa_codes: list[str] = []
        self.mfa_triggered = 0
        self.groups: list[dict] = []
        self.receiver_status: dict = {
            "protocol": "desktop_frontier",
            "state": "connected",
            "connected": True,
            "sync": {},
        }
        self.recovery_calls = 0

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True

    async def login(self, timeout: int = 300):
        self.login_calls.append(timeout)

    async def logout(self):
        return True

    async def import_login(self, cookie_str: str, ticket: dict | None = None):
        return True

    async def set_self_uid(self, uid):
        self.self_uid = uid

    async def fetch_groups(self):
        return list(self.groups)

    async def trigger_recovery(self):
        self.recovery_calls += 1
        return {"ok": True, "detail": "补拉完成"}

    def trigger_mfa_send(self):
        self.mfa_triggered += 1

    def submit_mfa_code(self, code: str):
        self.mfa_codes.append(code)

    async def stream(self):
        if False:  # pragma: no cover - 空异步生成器
            yield None

    async def events(self):
        if False:  # pragma: no cover
            yield None


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------
def make_msg(**overrides) -> InboundMessage:
    """构造一条默认文本私信，可按字段覆盖。"""
    data = {
        "source_platform": "douyin",
        "message_id": "1001",
        "conversation_id": "0:1:2001:3001",
        "peer_id": "2001",
        "peer_name": "测试用户",
        "type": MessageType.TEXT,
        "text": "hello world",
        "media_urls": [],
        "video_url": "",
        "card": None,
        "timestamp": 1700000000,
        "is_outgoing": False,
        "raw": {},
        "conversation_type": 1,
        "group_id": None,
        "sender_id": "2001",
        "sender_sec_uid": None,
    }
    data.update(overrides)
    return InboundMessage(**data)


def make_config(**overrides) -> dict:
    """构造最小插件配置；每次分配独立临时 data 目录。"""
    data_dir = tempfile.mkdtemp(prefix="dyf-test-")
    cfg = {
        "_data_dir": data_dir,
        "qq_adapter_id": "aiocqhttp",
        "routes": [],
        "default_target_group": "",
        "templates": [],
        "template_cards": [],
        "header_template": "[转发] {source} {peer_name} · {time}",
        "include_link": True,
        "max_message_length": 1000,
        "markdown_enabled": False,
        "sanitize_body": True,
        "card_enabled": False,
        "max_media_per_batch": 9,
        "dedup_enabled": True,
        "dedup_window_seconds": 300,
        "rate_limit_global_enabled": False,
        "rate_limit_sender_enabled": False,
        "retry_enabled": False,
        "retry_interval_seconds": 60,
        "retry_max_attempts": 3,
        "alert_target": "",
    }
    cfg.update(overrides)
    return cfg


__all__ = [
    "ActionRow",
    "AuthState",
    "Button",
    "FakeContext",
    "FakeGateway",
    "Image",
    "InboundMessage",
    "MessageChain",
    "MessageType",
    "Plain",
    "Video",
    "make_config",
    "make_msg",
]

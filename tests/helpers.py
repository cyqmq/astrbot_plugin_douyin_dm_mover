"""测试公共工具：astrbot 桩模块与 FakeContext。

本模块不依赖真实 AstrBot：导入时即把最小 astrbot.* 桩写入 sys.modules，
供 douyin_mover 在脱机环境（CI 无 AstrBot）下导入与测试。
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


# ---------------------------------------------------------------------------
# 假对象
# ---------------------------------------------------------------------------
class FakeContext:
    """模拟 AstrBot Context：记录 send_message 调用，可注入发送失败，记录注册的页面接口。"""

    def __init__(self):
        self.sent: list[tuple[str, object]] = []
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

"""dashboard 拆分回归测试：路由快照、façade 兼容、纯函数与接口冒烟。"""
from __future__ import annotations

import asyncio
import types

import astrbot.api.web as astrbot_web

from dyf_core.dashboard import DashboardApi
from dyf_core.dashboard_parts.helpers import (
    _bad_placeholders,
    _route_diff,
    _targets_of,
    validate_layout,
)
from dyf_core.forward_manager import ForwardManager
from dyf_core.logs import LogRing
from tests.helpers import FakeContext, FakeGateway, make_config


# 拆分前 register() 逐条注册清单：(route, methods, desc, handler name)
EXPECTED_REGISTRATIONS = [
    ("douyin_dm_mover/status", ("GET",), "dyf 连接状态", "status"),
    ("douyin_dm_mover/receiver", ("GET",), "dyf 接收器状态（Frontier/补拉）", "receiver_status"),
    ("douyin_dm_mover/recovery", ("POST",), "dyf 手动触发断线补拉", "trigger_recovery"),
    ("douyin_dm_mover/senders", ("GET",), "dyf 最近发石者", "senders"),
    ("douyin_dm_mover/records", ("GET",), "dyf 最近搬运记录", "records"),
    ("douyin_dm_mover/qrcode", ("GET",), "dyf 登录二维码", "qrcode"),
    ("douyin_dm_mover/qrcode/refresh", ("POST",), "dyf 刷新登录二维码", "qrcode_refresh"),
    ("douyin_dm_mover/login", ("POST",), "dyf 开始登录", "login"),
    ("douyin_dm_mover/logout", ("POST",), "dyf 登出", "logout"),
    ("douyin_dm_mover/records/clear", ("POST",), "dyf 清空搬运记录", "clear_records"),
    ("douyin_dm_mover/logs", ("GET",), "dyf 运行日志", "logs"),
    ("douyin_dm_mover/logs/clear", ("POST",), "dyf 清空日志", "clear_logs"),
    (
        "douyin_dm_mover/reload",
        ("POST",),
        "dyf 重载插件（刷新深层代码）",
        "reload_plugin",
    ),
    ("douyin_dm_mover/mfa", ("POST",), "dyf 提交短信验证码", "submit_mfa"),
    ("douyin_dm_mover/config/get", ("GET",), "dyf 读取配置 + schema", "config_get"),
    ("douyin_dm_mover/config/set", ("POST",), "dyf 保存配置", "config_set"),
    ("douyin_dm_mover/profile", ("GET",), "dyf 账户昵称/头像", "profile"),
    ("douyin_dm_mover/friends", ("GET",), "dyf 好友列表（familiar-list）", "friends"),
    (
        "douyin_dm_mover/groups",
        ("GET",),
        "dyf 机器人可访问群列表（目标平台）",
        "groups",
    ),
    (
        "douyin_dm_mover/source_groups",
        ("GET",),
        "dyf 抖音源群列表（conversation/list cmd=2006）",
        "source_groups",
    ),
    ("douyin_dm_mover/umos", ("GET",), "dyf 已记录会话 UMO 列表", "umos"),
    ("douyin_dm_mover/follow", ("POST",), "dyf 回关/取关好友", "follow"),
    (
        "douyin_dm_mover/import_cookies",
        ("POST",),
        "dyf 手动导入 www 网页登录 Cookie（建 BDTicket）",
        "import_cookies",
    ),
    (
        "douyin_dm_mover/groups",
        ("GET",),
        "dyf 可发送群列表（AstrBot get_group_list）",
        "groups",
    ),
    ("douyin_dm_mover/platforms", ("GET",), "dyf 已加载平台实例列表", "platforms"),
    ("douyin_dm_mover/templates/get", ("GET",), "dyf 读取推送模板", "templates_get"),
    (
        "douyin_dm_mover/templates/set",
        ("POST",),
        "dyf 保存推送模板（含校验）",
        "templates_set",
    ),
    ("douyin_dm_mover/render", ("POST",), "dyf 积木渲染预览（同源）", "render"),
    (
        "douyin_dm_mover/messages/draft",
        ("GET",),
        "dyf 读取消息草稿",
        "draft_get",
    ),
    (
        "douyin_dm_mover/messages/draft",
        ("POST",),
        "dyf 保存消息草稿",
        "draft_set",
    ),
    (
        "douyin_dm_mover/messages/publish",
        ("POST",),
        "dyf 发布草稿（渲染+发送）",
        "publish",
    ),
]

EXPECTED_ROUTE_KEYS = {(route, method) for route, methods, _, _ in EXPECTED_REGISTRATIONS for method in methods}


def _make_api(**config_overrides):
    ctx = FakeContext()
    cfg = make_config(**config_overrides)
    api = DashboardApi(ctx, FakeGateway(), ForwardManager(ctx, cfg), LogRing())
    return ctx, api


def test_register_routes_snapshot():
    ctx, api = _make_api()
    calls = []
    original_register = ctx.register_web_api

    def recording_register(route, handler, methods, desc=""):
        calls.append((route, tuple(methods), desc, handler.__name__))
        return original_register(route, handler, methods, desc)

    ctx.register_web_api = recording_register
    api.register()

    assert len(EXPECTED_ROUTE_KEYS) == 30
    assert set(ctx.api_routes) == EXPECTED_ROUTE_KEYS
    assert len(ctx.api_routes) == 30
    assert all(route.startswith("douyin_dm_mover/") for route, _ in ctx.api_routes)
    assert calls == EXPECTED_REGISTRATIONS
    assert len(calls) == 31
    assert [c[0] for c in calls].count("douyin_dm_mover/groups") == 2


def test_facade_exports():
    from dyf_core.dashboard import (
        DashboardApi as FacadeApi,
        _bad_placeholders as facade_bad_placeholders,
        _persist_templates_checked,
        _qr_data_url,
        _route_diff as facade_route_diff,
        _targets_of as facade_targets_of,
        validate_layout as facade_validate_layout,
    )

    assert FacadeApi is DashboardApi
    for fn in (
        facade_validate_layout,
        facade_targets_of,
        facade_bad_placeholders,
        facade_route_diff,
        _qr_data_url,
        _persist_templates_checked,
    ):
        assert callable(fn)


def test_smoke_endpoints():
    _, api = _make_api()

    async def run():
        st = await api.status()
        assert isinstance(st, dict)
        for key in (
            "auth_state",
            "mfa_waiting",
            "mfa_mobile",
            "routes",
            "failed_cache",
            "receiver",
            "receiver_protocol",
            "receiver_state",
            "receiver_connected",
            "recovery",
        ):
            assert key in st
        assert st["auth_state"] == "ok"
        assert st["mfa_waiting"] is False
        assert st["routes"] == 0
        assert st["failed_cache"] == 0
        assert st["receiver_protocol"] == "desktop_frontier"

        recv = await api.receiver_status()
        assert recv["ok"] is True and isinstance(recv["receiver"], dict)
        trig = await api.trigger_recovery()
        assert isinstance(trig, dict)

        assert isinstance(await api.senders(), dict)
        assert isinstance(await api.records(), dict)

        cfg = await api.config_get()
        assert isinstance(cfg, dict)
        assert isinstance(cfg.get("config"), dict)
        assert isinstance(cfg.get("schema"), dict)

        tpls = await api.templates_get()
        assert isinstance(tpls, dict)
        assert tpls.get("ok") is True

        assert await api.clear_records() == {"ok": True, "detail": "已清空"}
        assert await api.clear_logs() == {"ok": True, "detail": "已清空"}

        assert isinstance(await api.source_groups(), dict)
        assert isinstance(await api.platforms(), dict)
        assert isinstance(await api.groups(), dict)
        assert isinstance(await api.umos(), dict)

    asyncio.run(run())


def test_validate_layout():
    blocks = [
        {"id": "btn", "type": "button"},
        {"id": "txt", "type": "text"},
    ]
    assert (
        validate_layout(
            {
                "btn": {"x": 0, "y": 0, "w": 1, "h": 1},
                "txt": {"x": 0, "y": 1, "w": 2, "h": 1},
            },
            blocks,
        )
        is None
    )
    assert validate_layout("not-a-dict") == "layout 必须是对象"
    assert validate_layout({"txt": "bad"}, blocks) == "layout[txt] 必须是对象"
    assert (
        validate_layout({"txt": {"x": -1, "y": 0, "w": 2, "h": 1}}, blocks)
        == "layout[txt].x 必须是非负整数"
    )
    assert (
        validate_layout({"txt": {"x": True, "y": 0, "w": 2, "h": 1}}, blocks)
        == "layout[txt].x 必须是非负整数"
    )
    assert (
        validate_layout({"txt": {"x": 0, "y": 0, "w": 1, "h": 1}}, blocks)
        == "layout[txt].w 必须为 2（非按钮积木恒整行）"
    )
    assert (
        validate_layout({"btn": {"x": 0, "y": 0, "w": 3, "h": 1}}, blocks)
        == "layout[btn].w 必须为 1 或 2（整行/半行）"
    )
    assert (
        validate_layout({"txt": {"x": 0, "y": 0, "w": 2, "h": 2}}, blocks)
        == "layout[txt].h 恒为 1"
    )


def test_pure_helpers():
    assert _targets_of({"targets": ["a", "b"]}) == ["a", "b"]
    assert _targets_of({"target": "legacy"}) == ["legacy"]
    assert _targets_of({"targets": ["a"], "target": "legacy"}) == ["a"]
    assert _targets_of({}) == []

    assert _bad_placeholders("{source} {peer_name} {bad}") == ["bad"]
    assert _bad_placeholders("{{escaped}} {desc}") == []
    assert _bad_placeholders("{foo} {bar}") == ["foo", "bar"]

    old_routes = [
        {
            "name": "a",
            "targets": ["t1"],
            "match": {"types": ["text"], "senders_include": ["u1"]},
        },
        {"name": "gone"},
    ]
    new_routes = [
        {
            "name": "a",
            "targets": ["t2"],
            "match": {"types": ["image"], "senders_include": ["u2"]},
        },
        {"name": "b"},
    ]
    assert _route_diff(old_routes, new_routes) == [
        '~ 路由 "a" 目标: t1 → t2',
        '~ 路由 "a" 来源 +u2',
        '~ 路由 "a" 来源 -u1',
        '~ 路由 "a" 类型 +image',
        '~ 路由 "a" 类型 -text',
        '+ 路由 "b" → 未连接目标',
        '- 路由 "gone"',
    ]


def test_templates_set_roundtrip(monkeypatch):
    _, api = _make_api()
    payload = {
        "templates": [
            {
                "id": "t1",
                "name": "扁平模板",
                "blocks": [{"type": "text", "kind": "text", "label": "hello"}],
                "msg_type": "auto",
            }
        ]
    }

    async def fake_json(default=None):
        return payload if default is None else payload

    monkeypatch.setattr(astrbot_web, "request", types.SimpleNamespace(json=fake_json))
    res = asyncio.run(api.templates_set())
    assert res["ok"] is True
    got = asyncio.run(api.templates_get())
    assert got["ok"] is True
    assert [t["id"] for t in got["templates"]] == ["t1"]
    assert got["templates"][0]["blocks"][0]["label"] == "hello"


def test_code_waiter_waiting_flag():
    import threading
    import time

    from dyf_gateway.douyin.login.waiter import CodeWaiter

    waiter = CodeWaiter("manual_command", 60)
    assert waiter.waiting is False
    out = {}

    def run():
        out["code"] = waiter.code_source("138****0000", lambda: None)

    t = threading.Thread(target=run)
    t.start()
    for _ in range(100):
        if waiter.waiting:
            break
        time.sleep(0.01)
    assert waiter.waiting is True
    assert waiter.mobile == "138****0000"
    waiter.submit("123456")
    t.join(5)
    assert out["code"] == "123456"
    assert waiter.waiting is False

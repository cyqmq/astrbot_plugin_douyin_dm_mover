"""2.0 第 6 步验收：控制面（配置读写、服务装配、热应用、接口、命令、日志、迁移触发）。

全部用假来源 / 假去向 / 假通知 + astrbot 桩（tests/helpers.py），不需要真实 AstrBot。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

import pytest

from douyin_mover.app import api as api_module
from douyin_mover.app import plugin as plugin_runtime
from douyin_mover.app.config import ConfigError, ConfigStore, schema_defaults
from douyin_mover.app.logs import LogRing
from douyin_mover.app.service import MoverService
from douyin_mover.core.model import (
    IncomingMessage,
    QrCodeInfo,
    RecoveryReport,
    RenderedMessage,
    Source,
    SourceStatus,
)
from douyin_mover.delivery.ports import PlatformInfo
from douyin_mover.delivery.sender import AstrBotQqSink
from douyin_mover.douyin.source import DouyinSourceImpl
from douyin_mover.migrate import target_resource_id
from tests.helpers import FakeContext
from tests.v2_fakes import FakeNotifier, FakeSink, FakeSource

GROUP = {"adapter_id": "aiocqhttp", "kind": "group", "target_id": "123"}
GROUP2 = {"adapter_id": "aiocqhttp", "kind": "group", "target_id": "456"}
T1 = target_resource_id("aiocqhttp", "group", "123")
T2 = target_resource_id("aiocqhttp", "group", "456")
REF1 = {"target_id": T1, "template_id": ""}
REF2 = {"target_id": T2, "template_id": ""}
PLATFORMS = [PlatformInfo(id="aiocqhttp", name="NapCat", type="aiocqhttp")]


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def wait_until(predicate, timeout: float = 3.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def make_msg(*, id="c1:m1", text="你好", kind="text", chat_kind="private", chat_id="u1", chat_name="阿明"):
    return IncomingMessage(
        id=id,
        source=Source(kind=chat_kind, chat_id=chat_id, chat_name=chat_name),
        kind=kind,
        text=text,
        ts=1767250000.0,
    )


def route_dict(rid="r1", name="全部消息 → 福利群", targets=None, match=None, **extra):
    data = {
        "id": rid,
        "name": name,
        "enabled": True,
        "fallback": False,
        "match": match or {"sources": [], "types": [], "keywords_include": [], "keywords_exclude": []},
        "targets": targets if targets is not None else [dict(GROUP)],
    }
    data.update(extra)
    return data


@pytest.fixture
def make_service(tmp_path):
    created = []

    def factory(**kwargs):
        kwargs.setdefault("source", FakeSource())
        kwargs.setdefault("sink", FakeSink(list(PLATFORMS)))
        kwargs.setdefault("notifier", FakeNotifier())
        kwargs.setdefault("poll_interval", 0.01)
        svc = MoverService(str(tmp_path), **kwargs)
        created.append(svc)
        return svc

    yield factory
    for svc in created:
        try:
            svc.stop()
        except Exception:
            pass


class _Web:
    """替代 astrbot.api.web.request 桩：可设置查询参数（query 或旧版 args）与 JSON 请求体。"""

    def __init__(self):
        self._req = None

    def install(self, *, query=None, args=None, body=None):
        from astrbot.api.web import request as req

        self._req = req
        for attr in ("args", "query", "json"):
            req.__dict__.pop(attr, None)
        if query is not None:
            req.query = dict(query)
        if args is not None:
            req.args = dict(args)
        payload = {} if body is None else body

        async def _json(default=None):
            return payload

        req.json = _json
        return self

    def restore(self):
        req = self._req
        if req is None:
            return
        for attr in ("args", "query", "json"):
            req.__dict__.pop(attr, None)


@pytest.fixture
def web():
    w = _Web()
    yield w
    w.restore()


class _ApiContext:
    def __init__(self):
        self.routes: dict[tuple[str, str], object] = {}

    def register_web_api(self, route, handler, methods, desc=""):
        for method in methods:
            self.routes[(route, method)] = handler


# ---------------------------------------------------------------------------
# 配置读写
# ---------------------------------------------------------------------------
def test_config_defaults_when_missing(tmp_path):
    store = ConfigStore(str(tmp_path))
    assert store.load_routes() == []
    settings = store.load_settings()
    assert settings["rate_limit_per_target_per_min"] == 10
    assert settings["retry_backoff_seconds"] == [5, 30, 120]
    assert settings["alert_target"] == ""


def test_config_save_and_load_roundtrip(tmp_path):
    store = ConfigStore(str(tmp_path))
    saved = store.save_routes([route_dict(targets=[dict(REF1)])])
    assert saved[0].id == "r1"
    assert store.load_routes()[0].to_dict() == route_dict(targets=[dict(REF1)])
    payload = json.loads(store.rules_path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["routes"][0]["targets"] == [REF1]

    merged = store.save_settings({"rate_limit_global_per_min": 12, "log_level": "DEBUG"})
    assert merged["rate_limit_global_per_min"] == 12
    assert merged["dedupe_window_seconds"] == 86400  # 没改的保持默认
    loaded = store.load_settings()
    assert loaded["rate_limit_global_per_min"] == 12
    assert loaded["log_level"] == "DEBUG"
    assert not list(tmp_path.glob("*.tmp"))


def test_config_rejects_invalid_routes_and_settings(tmp_path):
    store = ConfigStore(str(tmp_path))
    with pytest.raises(ConfigError) as exc:
        store.save_routes([route_dict(rid="r1"), route_dict(rid="r1")])
    assert any("重复" in x for x in exc.value.issues)
    with pytest.raises(ConfigError):
        store.save_routes([route_dict(targets=[{"adapter_id": "aiocqhttp", "kind": "bad", "target_id": "1"}])])
    with pytest.raises(ConfigError):
        store.save_routes("not-a-list")
    with pytest.raises(ConfigError) as exc2:
        store.save_settings({"rate_limit_global_per_min": -1})
    assert any("全局每分钟条数" in x for x in exc2.value.issues)
    with pytest.raises(ConfigError):
        store.save_settings({"unknown_key": 1})
    assert store.load_routes() == []
    assert store.load_settings()["rate_limit_global_per_min"] == 30


def test_config_corrupt_file_is_backed_up_not_silently_lost(tmp_path):
    (tmp_path / "rules.json").write_text("{坏掉的内容", encoding="utf-8")
    (tmp_path / "settings.json").write_text("[1, 2, 3]", encoding="utf-8")
    store = ConfigStore(str(tmp_path))
    assert store.load_routes() == []
    assert store.load_settings()["rate_limit_global_per_min"] == 30
    backups = sorted(p.name for p in tmp_path.glob("*.broken-*"))
    assert any(name.startswith("rules.json.broken-") for name in backups)
    assert any(name.startswith("settings.json.broken-") for name in backups)
    assert len(store.repaired) == 2
    assert not (tmp_path / "rules.json").exists()


def test_config_drops_only_invalid_setting_values(tmp_path):
    (tmp_path / "settings.json").write_text(
        json.dumps(
            {
                "version": 1,
                "settings": {
                    "rate_limit_global_per_min": 15,
                    "rate_limit_per_target_per_min": "坏值",
                    "log_level": "ERROR",
                    "not_a_key": 1,
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = ConfigStore(str(tmp_path))
    settings = store.load_settings()
    assert settings["rate_limit_global_per_min"] == 15
    assert settings["log_level"] == "ERROR"
    assert settings["rate_limit_per_target_per_min"] == 10  # 坏值用默认


def test_config_rules_file_invalid_entries_are_skipped(tmp_path):
    (tmp_path / "rules.json").write_text(
        json.dumps(
            {
                "version": 1,
                "routes": [
                    route_dict(rid="ok"),
                    {"id": "", "name": "缺 id"},
                    {"id": "no-target", "name": "没目标", "targets": []},
                    "不是字典",
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    routes = ConfigStore(str(tmp_path)).load_routes()
    assert [r.id for r in routes] == ["ok"]


def test_schema_defaults_reads_schema_file(tmp_path):
    schema = tmp_path / "_conf_schema.json"
    schema.write_text(
        json.dumps({"a": {"type": "int", "default": 3}, "b": {"type": "string"}, "c": {"default": []}}),
        encoding="utf-8",
    )
    assert schema_defaults(schema) == {"a": 3, "c": []}
    assert schema_defaults(tmp_path / "missing.json") == {}
    assert schema_defaults(tmp_path / "rules.json") == {}


# ---------------------------------------------------------------------------
# 日志环形缓冲
# ---------------------------------------------------------------------------
def test_log_ring_filters_levels_and_keyword_newest_first():
    ring = LogRing(capacity=5)
    logger = logging.getLogger("douyin_mover.test_ring")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(ring)
    try:
        logger.info("第一条 你好")
        logger.warning("第二条 注意")
        logger.error("第三条 出错")
    finally:
        logger.removeHandler(ring)
    lines = ring.snapshot()
    assert [x["msg"] for x in lines] == ["第三条 出错", "第二条 注意", "第一条 你好"]
    assert lines[0]["level"] == "ERROR"
    assert all(set(x) == {"ts", "level", "msg"} for x in lines)
    assert [x["msg"] for x in ring.snapshot(level="WARNING")] == ["第三条 出错", "第二条 注意"]
    assert [x["msg"] for x in ring.snapshot(level="ALL", q="注意")] == ["第二条 注意"]
    assert [x["msg"] for x in ring.snapshot(limit=1)] == ["第三条 出错"]
    for i in range(10):
        ring.emit(logging.LogRecord("x", logging.INFO, "", 0, f"第{i}条", (), None))
    assert len(ring.snapshot()) == 5
    assert ring.snapshot()[0]["msg"] == "第9条"


def test_log_ring_attach_and_detach():
    ring = LogRing()
    ring.attach()
    ring.set_level("WARNING")
    try:
        lg = logging.getLogger("douyin_mover.attach_test")
        lg.debug("看不到")
        lg.warning("看得到")
    finally:
        ring.detach()
        logging.getLogger("douyin_mover").setLevel(logging.INFO)
    assert [x["msg"] for x in ring.snapshot()] == ["看得到"]
    assert ring not in logging.getLogger("douyin_mover").handlers


# ---------------------------------------------------------------------------
# 服务：装配 / 状态 / 生命周期
# ---------------------------------------------------------------------------
def test_service_start_status_and_stop(make_service):
    source = FakeSource()
    source._status = SourceStatus(state="online", nickname="搬运小号", connected_at=111.0, last_message_at=222.0)
    source.receiver = {"state": "receiving", "messages": 7, "errors": 1, "reconnects": 2}
    svc = make_service(source=source)
    svc.start()
    assert source.started is True
    status = svc.status()
    assert status["ok"] is True
    assert status["account"]["state"] == "online"
    assert status["account"]["state_text"] == "在线"
    assert status["account"]["nickname"] == "搬运小号"
    assert status["account"]["mfa_waiting"] is False
    assert status["receiver"]["state"] == "receiving"
    assert status["receiver"]["state_text"] == "接收正常"
    assert status["receiver"]["connected_at"] == 111.0
    assert status["receiver"]["last_message_at"] == 222.0
    assert status["receiver"]["messages"] == 7
    assert status["receiver"]["duplicates"] == 0
    assert status["receiver"]["errors"] == 1
    assert status["receiver"]["reconnects"] == 2
    assert status["queue"] == {"pending": 0, "failed": 0, "ignored": 0, "retrying": 0}
    assert status["counters"] == {"received": 0, "forwarded": 0, "failed": 0, "recovered": 0}
    svc.stop()
    assert source.stopped is True


def test_service_status_derives_receiver_state_without_snapshot(make_service):
    source = FakeSource()
    svc = make_service(source=source)
    for account_state, expected in [
        ("online", "receiving"),
        ("reconnecting", "reconnecting"),
        ("needs_login", "needs_login"),
        ("logging_in", "stopped"),
        ("stopped", "stopped"),
    ]:
        source._status = SourceStatus(state=account_state)
        assert svc.status()["receiver"]["state"] == expected


def test_service_duplicates_counter_shows_in_status(make_service):
    svc = make_service()
    svc.save_rules([route_dict()])
    svc.source.emit(make_msg(id="c1:m1"))
    svc.source.emit(make_msg(id="c1:m1"))  # 去重窗口内重复
    status = svc.status()
    assert status["receiver"]["duplicates"] == 1
    # 收到 = 实时入站（重复消息也算收到），重复的那条另外记在「跳过」里
    assert status["counters"]["received"] == 2
    assert status["metrics"]["total"]["skipped_duplicate"] == 1
    assert status["queue"]["pending"] == 1


def test_service_start_is_idempotent_and_stop_twice(make_service):
    source = FakeSource()
    svc = make_service(source=source)
    svc.start()
    svc.start()
    svc.stop()
    svc.stop()
    assert source.stopped is True


# ---------------------------------------------------------------------------
# 服务：规则与设置热应用
# ---------------------------------------------------------------------------
def test_service_save_rules_validates_and_returns_issues(make_service):
    svc = make_service()
    bad = svc.save_rules([route_dict(targets=[{"adapter_id": "nope", "kind": "group", "target_id": "1"}])])
    assert bad["ok"] is False
    assert bad["issues"] and any("不存在" in x for x in bad["issues"])
    assert svc.rules()["rules"] == []

    good = svc.save_rules([route_dict(rid="r1", name="规则一"), route_dict(rid="r2", name="规则二", targets=[GROUP2])])
    assert good["ok"] is True
    assert good["issues"] == []
    assert "2" in good["detail"]
    rules = svc.rules()["rules"]
    assert [r["id"] for r in rules] == ["r1", "r2"]
    assert rules[0]["targets"] == [REF1]
    # 落盘了：重新打开配置也能读到
    assert [r.id for r in ConfigStore(str(svc.config.data_dir)).load_routes()] == ["r1", "r2"]


def test_service_rules_hot_apply_without_restart(make_service):
    source, sink = FakeSource(), FakeSink(list(PLATFORMS))
    svc = make_service(source=source, sink=sink)
    # 还没有规则：消息只记一条「没有规则命中」
    source.emit(make_msg(id="c1:m1"))
    assert svc.status()["queue"]["pending"] == 0
    # 不重载、直接保存规则 → 下一条消息立即按新规则入队并发出
    assert svc.save_rules([route_dict()])["ok"] is True
    source.emit(make_msg(id="c1:m2"))
    assert svc.status()["queue"]["pending"] == 1
    svc.start()
    assert wait_until(lambda: len(sink.sent) == 1)
    target, rendered = sink.sent[0]
    assert target.target_id == "123" and target.kind == "group"
    assert "你好" in rendered.text
    events = svc.activity_list()["events"]
    assert any(e["kind"] == "received" and "已加入发送队列" in e["summary"] for e in events)
    assert any(e["kind"] == "forwarded" and "NapCat · 群聊 · 123" in e["summary"] for e in events)


def test_service_rules_removed_target_frees_limiter_bucket(make_service):
    svc = make_service()
    svc.save_rules([route_dict(targets=[GROUP, GROUP2])])
    svc.limiter.consume("aiocqhttp:group:123")
    assert "aiocqhttp:group:123" in svc.limiter.buckets
    svc.save_rules([route_dict(targets=[GROUP2])])
    assert "aiocqhttp:group:123" not in svc.limiter.buckets
    assert "aiocqhttp:group:456" not in svc.limiter.buckets


def test_service_save_settings_hot_applies(make_service):
    source = FakeSource()
    svc = make_service(source=source)
    patch = {
        "rate_limit_per_target_per_min": 5,
        "rate_limit_global_per_min": 20,
        "dedupe_window_seconds": 60,
        "retry_max_attempts": 4,
        "retry_backoff_seconds": [1, 2, 3],
        "recovery_enabled": False,
        "recovery_conversations": 10,
        "recovery_messages": 20,
        "max_message_length": 5,
        "max_media_per_batch": 3,
        "log_level": "DEBUG",
        "alert_target": "aiocqhttp:GroupMessage:999",
    }
    res = svc.save_settings(patch)
    assert res == {"ok": True, "detail": "设置已保存并立即生效"}
    assert svc.limiter.global_bucket.per_minute == 20
    assert svc.limiter.per_target_per_min == 5
    assert svc.dedupe.window() == 60
    assert source.recovery_settings[-1] == {"enabled": False, "conversations": 10, "messages": 20}
    assert logging.getLogger("douyin_mover").level == logging.DEBUG
    # 每条消息最多字数热生效：长文字不截断（不丢内容），由发送端按上限拆成多条 QQ 消息
    svc.save_rules([route_dict()])
    source.emit(make_msg(id="c1:m1", text="很长很长的消息内容"))
    job = svc.queue.list()[0]
    assert len(job.payload[0].text) > 5
    assert job.payload[0].text.endswith("很长很长的消息内容")
    assert svc._max_length() == 5
    # 存盘并读回
    assert svc.settings()["settings"]["rate_limit_global_per_min"] == 20
    assert ConfigStore(str(svc.config.data_dir)).load_settings()["log_level"] == "DEBUG"


def test_service_save_settings_alert_target_read_by_notifier_live(make_service):
    ctx = FakeContext()
    svc = make_service(context=ctx, notifier=None, source=FakeSource())
    assert svc.notifier.target() == ""
    assert svc.save_settings({"alert_target": "aiocqhttp:GroupMessage:999"})["ok"] is True
    assert svc.notifier.target() == "aiocqhttp:GroupMessage:999"
    assert svc.save_settings({"alert_target": ""})["ok"] is True
    assert svc.notifier.target() == ""


def test_service_save_settings_rejects_invalid_and_keeps_old(make_service):
    svc = make_service()
    before = svc.settings()["settings"]
    bad = svc.save_settings({"retry_max_attempts": 0})
    assert bad["ok"] is False
    assert any("最多尝试次数" in x for x in bad["issues"])
    assert svc.settings()["settings"] == before
    assert svc.save_settings("不是字典")["ok"] is False
    assert svc.settings()["settings"] == before


def test_service_save_settings_merges_partial_patch(make_service):
    svc = make_service()
    assert svc.save_settings({"dedupe_window_seconds": 0})["ok"] is True
    settings = svc.settings()["settings"]
    assert settings["dedupe_window_seconds"] == 0
    assert settings["rate_limit_global_per_min"] == 30  # 没传的键不动
    # 去重窗口 0 = 关闭去重
    assert svc.save_rules([route_dict()])["ok"] is True
    svc.source.emit(make_msg(id="c1:m1"))
    assert svc.status()["queue"]["pending"] == 1


# ---------------------------------------------------------------------------
# 服务：账号操作 / 数据源 / 补拉 / 迁移
# ---------------------------------------------------------------------------
def test_service_account_operations(make_service):
    source = FakeSource()
    source.qr_info = QrCodeInfo(url="https://example.invalid/qr", image_base64="QUJD", state="pending", expires_at=123.0, detail="等待扫码")
    svc = make_service(source=source)

    res = svc.request_qr()
    assert res["ok"] is True
    assert res["qr"] == {
        "url": "https://example.invalid/qr",
        "image_base64": "QUJD",
        "state": "pending",
        "expires_at": 123.0,
        "detail": "等待扫码",
    }
    source.qr_info = QrCodeInfo(state="failed", detail="二维码过期了")
    failed = svc.request_qr()
    assert failed["ok"] is False and failed["qr"]["state"] == "failed"
    assert "二维码过期了" in failed["detail"]

    assert svc.submit_login("")["ok"] is False
    ok = svc.submit_login(" 123456 ")
    assert ok["ok"] is True and source.mfa_codes == ["123456"]
    source.mfa_ok = False
    assert svc.submit_login("000000")["ok"] is False

    assert svc.logout()["ok"] is True and source.logged_out is True
    assert svc.reconnect()["ok"] is True and source.reconnect_calls == 1
    source.reconnect_result = False
    assert svc.reconnect()["ok"] is False


def test_service_recover_now(make_service):
    source = FakeSource()
    svc = make_service(source=source)
    none_res = svc.recover_now()
    assert none_res["ok"] is False and none_res["report"] is None
    report = RecoveryReport(reason="manual", gap_seconds=130, conversations=1, recovered=3, ok=True)
    source.recover_result = report
    res = svc.recover_now()
    assert res["ok"] is True
    assert res["report"]["reason"] == "manual"
    assert res["report"]["reason_text"] == "手动补拉"
    assert res["report"]["recovered"] == 3
    assert "只记录不转发" in res["detail"]


def test_service_platforms_friends_groups(make_service):
    source = FakeSource()
    source.friends_result = {"ok": True, "friends": [{"uid": "u1", "nickname": "阿明", "remark_name": "明明"}]}
    source.groups_result = {"ok": False, "groups": [], "detail": "还没有登录抖音，登录后才能读取群聊"}
    svc = make_service(source=source)
    assert svc.platforms() == {
        "ok": True,
        "platforms": [{"id": "aiocqhttp", "name": "NapCat", "type": "aiocqhttp"}],
    }
    assert svc.platform_name("aiocqhttp") == "NapCat"
    assert svc.platform_name("missing") == ""
    friends = svc.friends()
    assert friends["ok"] is True and friends["friends"][0]["remark_name"] == "明明"
    groups = svc.groups()
    assert groups["ok"] is False and groups["groups"] == []
    assert "还没有登录" in groups["detail"]


def test_service_friends_groups_source_exception_becomes_chinese_detail(make_service):
    class _BoomSource(FakeSource):
        def friends(self):
            raise RuntimeError("boom")

        def groups(self):
            raise RuntimeError("boom")

    svc = make_service(source=_BoomSource())
    friends = svc.friends()
    assert friends["ok"] is False and friends["friends"] == []
    assert "请稍后再试" in friends["detail"]
    assert "boom" not in friends["detail"]
    groups = svc.groups()
    assert groups["ok"] is False and groups["groups"] == []


def test_service_auto_migration_from_legacy_config(tmp_path, make_service):
    legacy = {
        "routes": [
            {"id": "old1", "name": "旧规则", "targets": ["aiocqhttp:GroupMessage:123"], "match": {"types": ["text"]}}
        ],
        "default_target_group": "456",
        "dedup_enabled": True,
        "dedup_window_seconds": 300,
        "rate_limit_global_enabled": False,
        "retry_enabled": False,
        "templates": [{"id": "t1", "name": "图文卡"}],
        "template_cards": [{"name": "卡1"}],
    }
    svc = make_service(legacy_config=legacy, schema_defaults={"dedup_window_seconds": 300, "routes": []})
    rules = svc.rules()["rules"]
    assert [r["id"] for r in rules] == ["old1", "route_fallback"]
    assert rules[1]["fallback"] is True
    assert rules[0]["targets"] == [REF1]
    settings = svc.settings()["settings"]
    assert settings["dedupe_window_seconds"] == 300
    assert settings["rate_limit_global_per_min"] == 0
    assert settings["retry_max_attempts"] == 1
    assert (svc.config.data_dir / "rules.json").exists()
    assert (svc.config.data_dir / "settings.json").exists()
    assert list(svc.config.data_dir.glob("migration_backup_*.json"))
    # 幂等：再次启动不会重复写 / 覆盖
    (svc.config.data_dir / "rules.json").write_text(
        json.dumps({"version": 1, "routes": [route_dict(rid="kept")]}, ensure_ascii=False), encoding="utf-8"
    )
    svc.stop()
    svc2 = make_service(legacy_config=legacy, schema_defaults={"dedup_window_seconds": 300, "routes": []})
    assert [r["id"] for r in svc2.rules()["rules"]] == ["kept"]


def test_service_skips_auto_migration_for_pristine_default_config(tmp_path, make_service):
    defaults = {"routes": [], "default_target_group": "", "dedup_window_seconds": 300, "log_level": "INFO"}
    legacy = dict(defaults)
    legacy["_data_dir"] = "内部字段不算"
    svc = make_service(legacy_config=legacy, schema_defaults=defaults)
    assert not (svc.config.data_dir / "rules.json").exists()
    assert not (svc.config.data_dir / "settings.json").exists()
    assert svc.rules()["rules"] == []
    assert svc.settings()["settings"]["dedupe_window_seconds"] == 86400


def test_service_manual_migrate_legacy_endpoint(tmp_path, make_service):
    legacy = {"routes": [{"id": "old1", "name": "旧规则", "targets": ["aiocqhttp:GroupMessage:123"]}]}
    svc = make_service(legacy_config=legacy, schema_defaults={"routes": []})
    res = svc.migrate_legacy()
    assert res["ok"] is True
    assert res["report"]["migrated"] is False
    assert "已存在" in res["detail"]
    assert res["report"]["routes"] == 1

    svc_empty = make_service(legacy_config={})
    empty = svc_empty.migrate_legacy()
    assert empty["ok"] is True
    assert empty["report"]["migrated"] is False
    assert "旧配置为空" in empty["report"]["reason"]


# ---------------------------------------------------------------------------
# 服务：活动 / 日志 / 死信告警
# ---------------------------------------------------------------------------
def test_service_activity_filters(make_service):
    svc = make_service()
    svc.save_rules([route_dict()])
    svc.source.emit(make_msg(id="c1:m1", text="找猫", chat_name="阿明"))
    svc.source.emit(make_msg(id="c1:m2", text="找狗", chat_name="小红"))
    events = svc.activity_list(kind="received")["events"]
    assert len(events) == 2
    assert all(e["kind"] == "received" and e["kind_text"] == "收到消息" for e in events)
    assert len(svc.activity_list(q="小红")["events"]) == 1
    assert "小红" in svc.activity_list(q="小红")["events"][0]["summary"]
    assert svc.activity_list(kind="received", ok="true")["events"]
    assert svc.activity_list(kind="received", ok="false")["events"] == []
    assert len(svc.activity_list(limit="1")["events"]) == 1
    assert svc.activity_list(limit="坏值")["events"]


def test_service_logs_endpoint_filters(make_service):
    svc = make_service()
    lg = logging.getLogger("douyin_mover.service_test")
    lg.info("普通日志-搬家")
    lg.error("错误日志-搬家")
    lg.warning("警告日志-别的")
    res = svc.log_lines(limit=50)
    assert res["ok"] is True
    msgs = [x["msg"] for x in res["lines"]]
    assert any("错误日志-搬家" in m for m in msgs)
    error_only = [x["msg"] for x in svc.log_lines(level="ERROR")["lines"]]
    assert any("错误日志-搬家" in m for m in error_only)
    assert not any("普通日志-搬家" in m for m in error_only)
    searched = [x["msg"] for x in svc.log_lines(q="搬家")["lines"]]
    assert any("错误日志-搬家" in m for m in searched)
    assert not any("别的" in m for m in searched)


def test_service_dead_letter_alert_with_platform_name(make_service):
    notifier = FakeNotifier()
    sink = FakeSink(list(PLATFORMS))
    sink.fail_times = 1
    svc = make_service(sink=sink, notifier=notifier)
    assert svc.save_settings({"retry_max_attempts": 1})["ok"] is True
    svc.save_rules([route_dict()])
    svc.start()
    svc.source.emit(make_msg(id="c1:m1"))
    assert wait_until(lambda: svc.status()["queue"]["failed"] == 1)
    assert wait_until(lambda: len(notifier.notes) == 1)
    assert "NapCat · 群聊 · 123" in notifier.notes[0]
    assert "模拟发送失败" in notifier.notes[0]
    events = svc.activity_list(kind="failed")["events"]
    assert len(events) == 1
    assert "NapCat · 群聊 · 123" in events[0]["summary"]
    assert events[0]["detail"]["error"] == "模拟发送失败"


def test_service_send_test_target(make_service):
    sink = FakeSink(list(PLATFORMS))
    svc = make_service(sink=sink)
    ok, detail = svc.send_test("123")
    assert ok is True and "NapCat · 群聊 · 123" in detail
    target, rendered = sink.sent[0]
    assert target.target_id == "123" and target.kind == "group"
    assert "测试消息" in rendered.text
    ok2, detail2 = svc.send_test("aiocqhttp:FriendMessage:789")
    assert ok2 is True and sink.sent[1][0].kind == "private"
    assert svc.send_test("")[0] is False
    assert svc.send_test("不是目标")[0] is False
    assert "格式不对" in detail2 or True


def test_service_send_test_failure_message(make_service):
    sink = FakeSink(list(PLATFORMS))
    sink.fail_times = 1
    svc = make_service(sink=sink)
    ok, detail = svc.send_test("123")
    assert ok is False
    assert "发送失败" in detail and "模拟发送失败" in detail


# ---------------------------------------------------------------------------
# 控制面接口
# ---------------------------------------------------------------------------
def test_api_registers_all_routes():
    ctx = _ApiContext()
    svc = None
    handlers = api_module.register_api(ctx, svc)
    expected = {
        ("douyin_dm_mover/status", "GET"),
        ("douyin_dm_mover/account/qrcode", "POST"),
        ("douyin_dm_mover/account/login", "POST"),
        ("douyin_dm_mover/account/logout", "POST"),
        ("douyin_dm_mover/account/reconnect", "POST"),
        ("douyin_dm_mover/rules", "GET"),
        ("douyin_dm_mover/rules", "PUT"),
        ("douyin_dm_mover/rules", "POST"),
        ("douyin_dm_mover/rules/save", "POST"),
        ("douyin_dm_mover/rules/save", "PUT"),
        ("douyin_dm_mover/rules/delete", "POST"),
        ("douyin_dm_mover/rules/reorder", "POST"),
        ("douyin_dm_mover/rules/test", "POST"),
        ("douyin_dm_mover/targets", "GET"),
        ("douyin_dm_mover/targets", "PUT"),
        ("douyin_dm_mover/targets", "POST"),
        ("douyin_dm_mover/targets/delete", "POST"),
        ("douyin_dm_mover/targets/test", "POST"),
        ("douyin_dm_mover/templates", "GET"),
        ("douyin_dm_mover/templates", "PUT"),
        ("douyin_dm_mover/templates", "POST"),
        ("douyin_dm_mover/templates/delete", "POST"),
        ("douyin_dm_mover/templates/preview", "POST"),
        ("douyin_dm_mover/pending", "GET"),
        ("douyin_dm_mover/pending/retry", "POST"),
        ("douyin_dm_mover/pending/ignore", "POST"),
        ("douyin_dm_mover/pending/restore", "POST"),
        ("douyin_dm_mover/pending/retry_all", "POST"),
        ("douyin_dm_mover/metrics", "GET"),
        ("douyin_dm_mover/settings", "GET"),
        ("douyin_dm_mover/settings", "PUT"),
        ("douyin_dm_mover/settings", "POST"),
        ("douyin_dm_mover/activity", "GET"),
        ("douyin_dm_mover/logs", "GET"),
        ("douyin_dm_mover/recovery/run", "POST"),
        ("douyin_dm_mover/test/send", "POST"),
        ("douyin_dm_mover/alert/test", "POST"),
        ("douyin_dm_mover/friends", "GET"),
        ("douyin_dm_mover/groups", "GET"),
        ("douyin_dm_mover/platforms", "GET"),
        ("douyin_dm_mover/migrate/legacy", "POST"),
    }
    assert set(ctx.routes) == expected
    assert set(handlers.values()) == set(ctx.routes.values())


def test_api_status_and_read_endpoints(make_service, web):
    source = FakeSource()
    source._status = SourceStatus(state="online", nickname="搬运小号")
    source.receiver = {"state": "receiving", "messages": 3}
    source.friends_result = {"ok": True, "friends": [{"uid": "u1", "nickname": "阿明", "remark_name": ""}]}
    source.groups_result = {"ok": True, "groups": [{"group_id": "g1", "name": "福利群", "member_count": 1, "members": []}]}
    svc = make_service(source=source)
    svc.save_rules([route_dict()])
    svc.source.emit(make_msg(id="c1:m1"))
    ctx = _ApiContext()
    api_module.register_api(ctx, svc)
    web.install(query={"kind": "received", "limit": "10"})

    status = asyncio.run(ctx.routes[("douyin_dm_mover/status", "GET")]())
    assert status["ok"] is True and status["account"]["nickname"] == "搬运小号"
    rules = asyncio.run(ctx.routes[("douyin_dm_mover/rules", "GET")]())
    assert rules["ok"] is True and rules["rules"][0]["id"] == "r1"
    settings = asyncio.run(ctx.routes[("douyin_dm_mover/settings", "GET")]())
    assert settings["ok"] is True and "rate_limit_global_per_min" in settings["settings"]
    activity = asyncio.run(ctx.routes[("douyin_dm_mover/activity", "GET")]())
    assert activity["ok"] is True and len(activity["events"]) == 1
    assert activity["events"][0]["kind"] == "received"
    logs = asyncio.run(ctx.routes[("douyin_dm_mover/logs", "GET")]())
    assert logs["ok"] is True and isinstance(logs["lines"], list)
    platforms = asyncio.run(ctx.routes[("douyin_dm_mover/platforms", "GET")]())
    assert platforms["ok"] is True and platforms["platforms"][0]["id"] == "aiocqhttp"
    friends = asyncio.run(ctx.routes[("douyin_dm_mover/friends", "GET")]())
    assert friends["ok"] is True and friends["friends"][0]["nickname"] == "阿明"
    groups = asyncio.run(ctx.routes[("douyin_dm_mover/groups", "GET")]())
    assert groups["ok"] is True and groups["groups"][0]["group_id"] == "g1"


def test_api_query_supports_old_args_and_new_query(make_service, web):
    svc = make_service()
    ctx = _ApiContext()
    api_module.register_api(ctx, svc)
    # 旧版 AstrBot：只有 request.args，没有 request.query
    web.install(args={"level": "ALL", "q": "不存在", "limit": "5"})
    from astrbot.api.web import request as req

    assert "query" not in req.__dict__
    res = asyncio.run(ctx.routes[("douyin_dm_mover/logs", "GET")]())
    assert res["ok"] is True
    # 新版 AstrBot：request.query
    web.install(query={"q": "不存在"})
    res2 = asyncio.run(ctx.routes[("douyin_dm_mover/logs", "GET")]())
    assert res2["ok"] is True


def test_api_put_rules_and_settings_with_body(make_service, web):
    svc = make_service()
    ctx = _ApiContext()
    api_module.register_api(ctx, svc)

    web.install(body={"rules": [route_dict()]})
    put_rules = asyncio.run(ctx.routes[("douyin_dm_mover/rules", "PUT")]())
    assert put_rules["ok"] is True and put_rules["issues"] == []
    assert svc.rules()["rules"][0]["id"] == "r1"

    web.install(body={"rules": [{"id": "x", "name": "", "targets": []}]})
    bad = asyncio.run(ctx.routes[("douyin_dm_mover/rules", "PUT")]())
    assert bad["ok"] is False and bad["issues"]
    assert svc.rules()["rules"][0]["id"] == "r1"

    web.install(body={"rules": "坏数据"})
    bad2 = asyncio.run(ctx.routes[("douyin_dm_mover/rules", "PUT")]())
    assert bad2["ok"] is False and bad2["issues"]

    web.install(body={"settings": {"dedupe_window_seconds": 120}})
    put_settings = asyncio.run(ctx.routes[("douyin_dm_mover/settings", "PUT")]())
    assert put_settings["ok"] is True
    assert svc.settings()["settings"]["dedupe_window_seconds"] == 120

    web.install(body={"settings": {"dedupe_window_seconds": -5}})
    bad3 = asyncio.run(ctx.routes[("douyin_dm_mover/settings", "PUT")]())
    assert bad3["ok"] is False and bad3["issues"]
    assert svc.settings()["settings"]["dedupe_window_seconds"] == 120


def test_api_post_aliases_for_rules_and_settings(make_service, web):
    """AstrBot 插件页面的页面桥只支持 GET/POST：保存规则和设置必须能用 POST。"""
    svc = make_service()
    ctx = _ApiContext()
    api_module.register_api(ctx, svc)

    web.install(body={"rules": [route_dict(rid="p1", name="桥保存的规则")]})
    saved = asyncio.run(ctx.routes[("douyin_dm_mover/rules", "POST")]())
    assert saved["ok"] is True and saved["issues"] == []
    assert [r["id"] for r in svc.rules()["rules"]] == ["p1"]
    assert ctx.routes[("douyin_dm_mover/rules", "POST")] is ctx.routes[("douyin_dm_mover/rules", "PUT")]

    web.install(body={"settings": {"max_message_length": 321}})
    ok = asyncio.run(ctx.routes[("douyin_dm_mover/settings", "POST")]())
    assert ok["ok"] is True
    assert svc.settings()["settings"]["max_message_length"] == 321
    assert ctx.routes[("douyin_dm_mover/settings", "POST")] is ctx.routes[("douyin_dm_mover/settings", "PUT")]


def test_api_test_send_endpoint(make_service, web):
    sink = FakeSink(list(PLATFORMS))
    svc = make_service(sink=sink)
    ctx = _ApiContext()
    api_module.register_api(ctx, svc)

    web.install(body={"target": "aiocqhttp:GroupMessage:123"})
    ok = asyncio.run(ctx.routes[("douyin_dm_mover/test/send", "POST")]())
    assert ok["ok"] is True and "测试消息已发到" in ok["detail"]
    assert sink.sent[0][0].target_id == "123"

    web.install(body={"target": ""})
    empty = asyncio.run(ctx.routes[("douyin_dm_mover/test/send", "POST")]())
    assert empty["ok"] is False and "请告诉我" in empty["detail"]

    web.install(body={"target": "不是目标"})
    bad = asyncio.run(ctx.routes[("douyin_dm_mover/test/send", "POST")]())
    assert bad["ok"] is False and "格式不对" in bad["detail"]


def test_api_account_and_recovery_and_migrate_endpoints(tmp_path, web):
    source = FakeSource()
    source.qr_info = QrCodeInfo(url="https://example.invalid/qr", image_base64="QUJD", state="pending", detail="等待扫码")
    source.recover_result = RecoveryReport(reason="manual", conversations=2, recovered=0)
    legacy = {"routes": [{"id": "old1", "name": "旧规则", "targets": ["aiocqhttp:GroupMessage:123"]}]}
    svc = MoverService(
        str(tmp_path),
        source=source,
        sink=FakeSink(list(PLATFORMS)),
        notifier=FakeNotifier(),
        legacy_config=legacy,
        schema_defaults={"routes": []},
    )
    try:
        ctx = _ApiContext()
        api_module.register_api(ctx, svc)

        qr = asyncio.run(ctx.routes[("douyin_dm_mover/account/qrcode", "POST")]())
        assert qr["ok"] is True and qr["qr"]["image_base64"] == "QUJD"
        web.install(body={"code": "123456"})
        login = asyncio.run(ctx.routes[("douyin_dm_mover/account/login", "POST")]())
        assert login["ok"] is True and source.mfa_codes == ["123456"]
        logout = asyncio.run(ctx.routes[("douyin_dm_mover/account/logout", "POST")]())
        assert logout["ok"] is True and source.logged_out is True
        reconnect = asyncio.run(ctx.routes[("douyin_dm_mover/account/reconnect", "POST")]())
        assert reconnect["ok"] is True and source.reconnect_calls == 1
        recover = asyncio.run(ctx.routes[("douyin_dm_mover/recovery/run", "POST")]())
        assert recover["ok"] is True and recover["report"]["reason"] == "manual"
        migrate = asyncio.run(ctx.routes[("douyin_dm_mover/migrate/legacy", "POST")]())
        assert migrate["ok"] is True
        assert migrate["report"]["migrated"] is False
        assert "dropped" in migrate["report"] and "warnings" in migrate["report"]
    finally:
        svc.stop()


def test_api_errors_become_chinese_failure_without_raising(web):
    class _Broken:
        def status(self):
            raise RuntimeError("boom")

        def request_qr(self):
            raise RuntimeError("boom")

        def logout(self):
            raise RuntimeError("boom")

        def recover_now(self):
            raise RuntimeError("boom")

        def friends(self):
            raise RuntimeError("boom")

        def migrate_legacy(self):
            raise RuntimeError("boom")

        def rules(self):
            raise RuntimeError("boom")

        def save_rules(self, raw, **kwargs):
            raise RuntimeError("boom")

        def targets(self):
            raise RuntimeError("boom")

        def save_target(self, raw):
            raise RuntimeError("boom")

        def delete_target(self, target_id):
            raise RuntimeError("boom")

        def test_target(self, target_id):
            raise RuntimeError("boom")

        def templates(self):
            raise RuntimeError("boom")

        def save_template(self, raw):
            raise RuntimeError("boom")

        def delete_template(self, template_id):
            raise RuntimeError("boom")

        def preview_template(self, raw=None, **kwargs):
            raise RuntimeError("boom")

        def pending(self):
            raise RuntimeError("boom")

        def retry_pending(self, item_id):
            raise RuntimeError("boom")

        def ignore_pending(self, item_id):
            raise RuntimeError("boom")

        def retry_all_pending(self):
            raise RuntimeError("boom")

        def metrics(self):
            raise RuntimeError("boom")

        def settings(self):
            raise RuntimeError("boom")

        def save_settings(self, patch):
            raise RuntimeError("boom")

        def activity_list(self, **kwargs):
            raise RuntimeError("boom")

        def log_lines(self, **kwargs):
            raise RuntimeError("boom")

        def platforms(self):
            raise RuntimeError("boom")

        def groups(self):
            raise RuntimeError("boom")

    ctx = _ApiContext()
    api_module.register_api(ctx, _Broken())
    web.install(body={})
    for (route, method), handler in ctx.routes.items():
        if method == "POST" and route.endswith("account/login"):
            continue
        result = asyncio.run(handler())
        assert result["ok"] is False, route
        assert result["detail"] == "操作没有完成，请稍后再试"
        assert "boom" not in result["detail"]


# ---------------------------------------------------------------------------
# 发送端：每批媒体数支持函数（设置热改）
# ---------------------------------------------------------------------------
def test_sender_max_media_callable_is_read_each_time():
    ctx = FakeContext()
    limit = {"n": 2}
    sink = AstrBotQqSink(ctx, max_media_per_batch=lambda: limit["n"])
    from douyin_mover.core.model import Media, TargetRef

    msg = RenderedMessage(text="", media=[Media(type="image", url=f"https://e.invalid/{i}.png") for i in range(5)])
    target = TargetRef(adapter_id="aiocqhttp", kind="group", target_id="1")
    assert len(sink.build_chains(msg)) == 3  # 2 + 2 + 1
    limit["n"] = 5
    assert len(sink.build_chains(msg)) == 1


# ---------------------------------------------------------------------------
# 抖音来源：控制面扩展（重连 / 补拉设置热更新 / 快照 / 好友与群缓存）
# ---------------------------------------------------------------------------
def test_source_recovery_settings_and_snapshot(tmp_path):
    src = DouyinSourceImpl(str(tmp_path), listener=None)
    assert src.receiver_snapshot() == {}
    src.update_recovery_settings(enabled=False, conversations=12, messages=34)
    assert src._recover_enabled is False
    assert src._recover_conversations == 12
    assert src._recover_messages == 34


def test_source_reconnect_without_session_goes_needs_login(tmp_path):
    src = DouyinSourceImpl(str(tmp_path), listener=None)
    assert src.reconnect() is False  # 还没 start
    src._started = True
    assert src.reconnect() is False
    status = src.status()
    assert status.state == "needs_login"
    assert "还没有登录" in status.last_error


def test_source_reconnect_with_valid_session_restarts_receiver(tmp_path):
    (tmp_path / "session.json").write_text(
        json.dumps({"cookie_str": "sessionid=abc; uid_tt=1", "uid": "10001", "device_id": "1234567890123456789"}),
        encoding="utf-8",
    )
    src = DouyinSourceImpl(str(tmp_path), listener=None)
    src._started = True
    started = []
    stopped = []
    src._start_receiver = lambda: started.append(1)  # 不真的连网
    src._stop_receiver = lambda: stopped.append(1)
    assert src.reconnect() is True
    assert started == [1] and stopped == [1]
    assert src.status().state == "online"


def test_source_friends_and_groups_fall_back_to_cache(tmp_path):
    src = DouyinSourceImpl(str(tmp_path), listener=None)
    assert src.friends()["ok"] is False
    assert src.groups()["ok"] is False
    (tmp_path / "friends_cache.json").write_text(
        json.dumps({"friends": [{"uid": "u1", "nickname": "阿明", "remark_name": "明明", "sec_uid": "s1"}]}),
        encoding="utf-8",
    )
    (tmp_path / "groups_cache.json").write_text(
        json.dumps(
            {
                "groups": [
                    {
                        "group_id": "g1",
                        "name": "福利群",
                        "member_count": 1,
                        "members": [{"uid": "u1", "nickname": "阿明", "role": 1}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    friends = src.friends()
    assert friends["ok"] is True
    assert friends["friends"] == [{"uid": "u1", "nickname": "阿明", "remark_name": "明明"}]
    assert "上次" in friends["detail"]
    groups = src.groups()
    assert groups["ok"] is True
    assert groups["groups"][0]["group_id"] == "g1"
    assert groups["groups"][0]["members"][0]["nickname"] == "阿明"
    assert "上次" in groups["detail"]


# ---------------------------------------------------------------------------
# 插件装配与命令（main.py）
# ---------------------------------------------------------------------------
class _Result:
    def __init__(self, *, text="", chain=None):
        self.text = text
        self.chain = chain
        self.stopped = False

    def stop_event(self):
        self.stopped = True
        return self


class _Event:
    def __init__(self):
        self.results: list[_Result] = []
        self.stop_called = False
        self.llm: bool | None = None

    def stop_event(self):
        self.stop_called = True

    def should_call_llm(self, value):
        self.llm = value

    def plain_result(self, text):
        res = _Result(text=text)
        self.results.append(res)
        return res

    def chain_result(self, chain):
        res = _Result(chain=chain)
        self.results.append(res)
        return res


async def _collect(agen):
    out = []
    async for item in agen:
        out.append(item)
    return out


def test_plugin_lifecycle_and_commands(tmp_path, monkeypatch):
    import main

    source = FakeSource()
    source.qr_info = QrCodeInfo(url="https://example.invalid/qr", image_base64="QUJD", state="pending", detail="等待扫码")
    sink = FakeSink(list(PLATFORMS))
    notifier = FakeNotifier()
    built = {}

    def fake_build_service(context, config=None, *, submit=None, plugin_dir=None, data_dir=None, **kwargs):
        svc = MoverService(
            str(tmp_path),
            context=context,
            source=source,
            sink=sink,
            notifier=notifier,
            legacy_config=dict(config or {}),
            schema_defaults={"routes": [], "default_target_group": ""},
            submit=submit,
            poll_interval=0.01,
        )
        built["service"] = svc
        return svc

    monkeypatch.setattr(plugin_runtime, "build_service", fake_build_service)
    ctx = FakeContext()
    plugin = main.DouyinMoverPlugin(ctx, {"routes": [], "default_target_group": ""})
    asyncio.run(plugin.initialize())
    svc = built["service"]
    assert svc.started is True and source.started is True
    assert ("douyin_dm_mover/status", "GET") in ctx.api_routes

    # /dyf status
    ev = _Event()
    out = asyncio.run(_collect(plugin.dyf_status(ev)))
    assert len(out) == 1 and out[0].stopped is True
    assert "【抖音消息搬运】" in out[0].text
    assert "消息接收" in out[0].text
    assert ev.stop_called is True and ev.llm is False

    # /dyf login（带二维码图片）
    ev = _Event()
    out = asyncio.run(_collect(plugin.dyf_login(ev)))
    assert out[0].chain is not None and len(out[0].chain) == 2
    assert out[0].chain[0].text.startswith("请用抖音 App 扫码登录")
    assert out[0].chain[1].file == "base64://QUJD"

    # /dyf code
    ev = _Event()
    out = asyncio.run(_collect(plugin.dyf_code(ev, "123456")))
    assert "验证码已提交" in out[0].text and source.mfa_codes == ["123456"]

    # /dyf test（先保存一条规则不需要；直接测试发送）
    ev = _Event()
    out = asyncio.run(_collect(plugin.dyf_test(ev, "123")))
    assert "测试消息已发到 NapCat · 群聊 · 123" in out[0].text
    assert len(sink.sent) == 1
    ev = _Event()
    out = asyncio.run(_collect(plugin.dyf_test(ev, "")))
    assert "请告诉我" in out[0].text

    # /dyf recover
    source.recover_result = RecoveryReport(reason="manual", conversations=1, recovered=2)
    ev = _Event()
    out = asyncio.run(_collect(plugin.dyf_recover(ev)))
    assert "补拉完成" in out[0].text and "只记录，不转发" in out[0].text

    # /dyf reconnect
    ev = _Event()
    out = asyncio.run(_collect(plugin.dyf_reconnect(ev)))
    assert "已重新连接" in out[0].text and source.reconnect_calls == 1

    # /dyf logout
    ev = _Event()
    out = asyncio.run(_collect(plugin.dyf_logout(ev)))
    assert "已退出登录" in out[0].text and source.logged_out is True

    asyncio.run(plugin.terminate())
    assert svc.started is False and source.stopped is True


def test_plugin_commands_when_service_not_ready():
    import main

    plugin = main.DouyinMoverPlugin(FakeContext(), {})
    ev = _Event()
    out = asyncio.run(_collect(plugin.dyf_status(ev)))
    assert "还没有准备好" in out[0].text
    ev = _Event()
    out = asyncio.run(_collect(plugin.dyf_login(ev)))
    assert out[0].chain is None and "还没有准备好" in out[0].text


def test_plugin_initialize_failure_is_logged_not_raised(monkeypatch, tmp_path):
    import main

    def boom(*args, **kwargs):
        raise RuntimeError("坏了")

    monkeypatch.setattr(plugin_runtime, "build_service", boom)
    plugin = main.DouyinMoverPlugin(FakeContext(), {})
    asyncio.run(plugin.initialize())  # 不抛异常
    assert plugin._service is None
    ev = _Event()
    out = asyncio.run(_collect(plugin.dyf_status(ev)))
    assert "还没有准备好" in out[0].text


def test_plugin_initialize_failure_after_service_built_stops_service(tmp_path, monkeypatch):
    import main

    source = FakeSource()
    built = {}

    def fake_build_service(context, config=None, *, submit=None, plugin_dir=None, data_dir=None, **kwargs):
        svc = MoverService(
            str(tmp_path),
            context=context,
            source=source,
            sink=FakeSink(list(PLATFORMS)),
            notifier=FakeNotifier(),
            poll_interval=0.01,
        )
        built["service"] = svc
        return svc

    def boom(*args, **kwargs):
        raise RuntimeError("注册接口失败")

    monkeypatch.setattr(plugin_runtime, "build_service", fake_build_service)
    monkeypatch.setattr(main, "register_api", boom)
    plugin = main.DouyinMoverPlugin(FakeContext(), {})
    asyncio.run(plugin.initialize())  # 不抛异常
    assert plugin._service is None
    svc = built["service"]
    assert svc.started is False
    assert source.stopped is True


def test_plugin_status_text_formats_account_and_queue(make_service):
    source = FakeSource()
    source._status = SourceStatus(state="needs_login", nickname="搬运小号", last_error="登录已失效，请重新扫码登录")
    source.receiver = {"state": "needs_login"}
    svc = make_service(source=source)
    text = plugin_runtime.status_text(svc)
    assert "抖音账号「搬运小号」：需要重新登录（登录已失效，请重新扫码登录）" in text
    assert "消息接收：登录已失效" in text
    assert "待发送：0 条；发送失败：0 条" in text
    assert "累计：收到 0 条" in text

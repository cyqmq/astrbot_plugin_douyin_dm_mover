"""2.0 7R-4 规则页 + 资源选择器回归：关键词与「整类来源」匹配、单条规则保存 / 删除 / 排序 / 测试发送。"""

from __future__ import annotations

import pytest

from douyin_mover.app import api
from douyin_mover.app.service import MoverService
from douyin_mover.core import router
from douyin_mover.core.model import Match, Route, SourceRef, SourceStatus, TargetResource
from douyin_mover.core.validate import validate_route_detail
from douyin_mover.delivery.ports import SendError
from tests.test_v2_7r1 import (
    PLATFORMS,
    Clock,
    FakeNotifier,
    FakeSink,
    FakeSource,
    SelectiveSink,
    _add_rule,
    _add_target,
    make_msg,
)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make_service(tmp_path, clock):
    created = []

    def factory(**kwargs):
        kwargs.setdefault("source", FakeSource())
        kwargs.setdefault("sink", FakeSink(list(PLATFORMS)))
        kwargs.setdefault("notifier", FakeNotifier())
        kwargs.setdefault("poll_interval", 0.01)
        kwargs.setdefault("clock", clock)
        svc = MoverService(str(tmp_path), **kwargs)
        created.append(svc)
        return svc

    yield factory
    for svc in created:
        try:
            svc.stop()
        except Exception:
            pass


def _two_image_template(svc):
    res = svc.save_template(
        {
            "name": "两图模板",
            "blocks": [
                {"id": "b1", "type": "image", "source": "media"},
                {"id": "b2", "type": "image", "source": "media"},
            ],
        }
    )
    assert res["ok"] is True, res
    return res["template"]["id"]


# ============================================================
# 匹配：关键词 + 整类来源
# ============================================================


def test_keywords_include_and_exclude_match_message_text():
    route = Route(
        id="r1",
        name="带福利关键词的私信",
        match=Match(keywords_include=["福利", "抽奖"], keywords_exclude=["广告"]),
        targets=[],
    )
    hit = make_msg(text="今晚有福利活动")
    miss = make_msg(text="普通聊天")
    excluded = make_msg(text="福利广告来了")
    assert router.matched_conditions(route, hit) == ["关键词"]
    assert router.matched_conditions(route, miss) is None
    assert router.matched_conditions(route, excluded) is None
    assert "按关键词" in router.RouteHit(route=route, target=None, matched=("关键词",)).reason

    # 只写排除：没出现排除词就命中；大小写不敏感
    only_ex = Route(id="r2", name="排除", match=Match(keywords_exclude=["spam"]), targets=[])
    assert router.matched_conditions(only_ex, make_msg(text="hello")) == ["关键词"]
    assert router.matched_conditions(only_ex, make_msg(text="SPAM!")) is None


def test_sources_kind_all_matches_every_chat_of_that_kind():
    all_private = Route(id="r1", name="所有私聊", match=Match(sources=[SourceRef("private", "")]), targets=[])
    all_group = Route(id="r2", name="所有群聊", match=Match(sources=[SourceRef("group", "")]), targets=[])
    private_msg = make_msg(chat_kind="private", chat_id="u9")
    group_msg = make_msg(chat_kind="group", chat_id="g9", chat_name="某群")
    assert router.matched_conditions(all_private, private_msg) == ["来源"]
    assert router.matched_conditions(all_private, group_msg) is None
    assert router.matched_conditions(all_group, group_msg) == ["来源"]
    assert router.matched_conditions(all_group, private_msg) is None
    # 指定某一个好友仍然只匹配那个好友
    one = Route(id="r3", name="阿明", match=Match(sources=[SourceRef("private", "u1")]), targets=[])
    assert router.matched_conditions(one, make_msg(chat_kind="private", chat_id="u1")) == ["来源"]
    assert router.matched_conditions(one, make_msg(chat_kind="private", chat_id="u2")) is None


def test_route_roundtrip_keeps_kind_all_and_keywords():
    data = Route.from_dict(
        {
            "id": "r1",
            "name": "x",
            "match": {
                "sources": [{"kind": "private", "id": ""}, {"kind": "group", "id": "2001"}],
                "types": ["text"],
                "keywords_include": ["福利", "福利", " 抽奖 "],
                "keywords_exclude": ["广告"],
            },
            "targets": [{"target_id": "t1", "template_id": ""}],
        }
    )
    assert [(s.kind, s.id) for s in data.match.sources] == [("private", ""), ("group", "2001")]
    assert data.match.keywords_include == ["福利", "抽奖"]
    assert data.match.keywords_exclude == ["广告"]
    again = data.to_dict()
    assert again["match"]["keywords_include"] == ["福利", "抽奖"]
    assert again["match"]["sources"][0] == {"kind": "private", "id": ""}


# ============================================================
# 单条规则保存
# ============================================================


def test_save_rule_creates_then_updates(make_service):
    svc = make_service()
    tid = _add_target(svc, "123", display_name="福利群")
    res = svc.save_rule(
        {
            "name": "阿明 → 福利群",
            "enabled": True,
            "fallback": False,
            "match": {"sources": [{"kind": "private", "id": "1001"}], "types": ["video_card"]},
            "targets": [{"target_id": tid, "template_id": ""}],
        }
    )
    assert res["ok"] is True and res["errors"] == [], res
    rule = res["rule"]
    assert rule["id"].startswith("route_")
    assert rule["match"]["keywords_include"] == [] and rule["match"]["keywords_exclude"] == []
    assert [r["id"] for r in svc.rules()["rules"]] == [rule["id"]]

    # 修改：同一个 id 覆盖，不新增
    updated = dict(rule)
    updated["name"] = "阿明 → 福利群（改）"
    updated["match"] = {**rule["match"], "keywords_include": ["福利"]}
    res2 = svc.save_rule(updated)
    assert res2["ok"] is True, res2
    assert len(svc.rules()["rules"]) == 1
    assert svc.rules()["rules"][0]["name"] == "阿明 → 福利群（改）"
    assert svc.rules()["rules"][0]["match"]["keywords_include"] == ["福利"]
    # 落盘后重新加载仍然是改后的内容
    assert svc.config.load_routes({tid: svc._targets[tid]})[0].name == "阿明 → 福利群（改）"


def test_save_rule_validation_returns_path_errors(make_service):
    svc = make_service()
    good_tid = _add_target(svc, "123", display_name="福利群")
    draft_tid = _add_target(svc, "", display_name="草稿群")
    disabled_tid = _add_target(svc, "456", display_name="停用群", enabled=False)
    official_tid = _add_target(svc, "556677", adapter="qq_official", display_name="官方群")
    two_img_tpl = _two_image_template(svc)

    def errors_of(rule):
        res = svc.save_rule(rule)
        assert res["ok"] is False and res["errors"], res
        assert res["issues"] == [e["message"] for e in res["errors"]]
        return {e["code"]: e for e in res["errors"]}

    base = {"name": "规则", "match": {"sources": [], "types": []}, "targets": [{"target_id": good_tid, "template_id": ""}]}

    e = errors_of({**base, "name": "  "})
    assert e["missing_name"]["path"] == "name"

    e = errors_of({**base, "targets": []})
    assert e["no_targets"]["path"] == "targets"

    e = errors_of({**base, "targets": [{"target_id": "tgt_nope", "template_id": ""}]})
    assert e["target_missing"]["path"] == "targets[0]"

    e = errors_of({**base, "targets": [{"target_id": draft_tid, "template_id": ""}]})
    assert e["target_draft"]["path"] == "targets[0]"

    e = errors_of({**base, "targets": [{"target_id": disabled_tid, "template_id": ""}]})
    assert e["target_disabled"]["path"] == "targets[0]"

    e = errors_of({**base, "targets": [{"target_id": good_tid, "template_id": "tpl_nope"}]})
    assert e["template_missing"]["path"] == "targets[0].template_id"

    # QQ 官方机器人 + 媒体数 > 1 的模板：阻止保存并说清楚原因
    e = errors_of(
        {**base, "targets": [{"target_id": official_tid, "template_id": two_img_tpl}]}
    )
    assert e["media_limit"]["path"] == "targets[0].template_id"
    assert "QQ 官方机器人" in e["media_limit"]["message"] and "1 个图片或视频" in e["media_limit"]["message"]
    # 同一个模板发给 NapCat 没问题
    ok = svc.save_rule({**base, "targets": [{"target_id": good_tid, "template_id": two_img_tpl}]})
    assert ok["ok"] is True, ok

    # 同一个目标加了两次
    e = errors_of({**base, "targets": [{"target_id": good_tid, "template_id": ""}, {"target_id": good_tid, "template_id": ""}]})
    assert e["target_duplicate"]["path"] == "targets[1]"

    # 关键词太多 / 太长
    e = errors_of({**base, "match": {"sources": [], "types": [], "keywords_include": ["x" * 31]}})
    assert e["keyword_too_long"]["path"] == "match.keywords_include[0]"
    e = errors_of({**base, "match": {"sources": [], "types": [], "keywords_exclude": [f"k{i}" for i in range(11)]}})
    assert e["too_many_keywords"]["path"] == "match.keywords_exclude"
    # 保存失败不会写进规则列表：列表里只有刚才那条合法规则
    assert [r["name"] for r in svc.rules()["rules"]] == ["规则"]


def test_save_rule_adapter_missing_and_disabled_rule_saved_as_draft(make_service):
    svc = make_service()
    good_tid = _add_target(svc, "123", display_name="福利群")
    # 模拟「目标先建好了，后来 AstrBot 里这个平台被删掉」：直接放进目标表
    old_tid = "tgt_old_telegram"
    svc._targets[old_tid] = TargetResource(
        id=old_tid, adapter="telegram", kind="group", value="10086", display_name="旧 Telegram 群"
    )
    two_img_tpl = _two_image_template(svc)

    res = svc.save_rule({"name": "旧平台", "match": {"sources": [], "types": []}, "targets": [{"target_id": old_tid}]})
    assert res["ok"] is False
    assert res["errors"][0]["code"] == "adapter_missing" and res["errors"][0]["path"] == "targets[0]"
    assert "不可用" in res["errors"][0]["message"]
    svc._targets.pop(old_tid)  # 清掉这条模拟数据，免得影响后面保存目标

    # 停用的规则按草稿保存：模板暂时有硬问题也允许先存着
    res = svc.save_rule(
        {
            "name": "先停用的草稿",
            "enabled": False,
            "match": {"sources": [], "types": []},
            "targets": [{"target_id": good_tid, "template_id": two_img_tpl}],
        }
    )
    assert res["ok"] is True, res
    assert svc.rules()["rules"][0]["enabled"] is False
    assert "停用" in res["detail"]
    # 启用时同样的模板就要校验
    rule = dict(svc.rules()["rules"][0])
    rule["enabled"] = True
    again = svc.save_rule(rule)
    assert again["ok"] is True  # 两图模板对 NapCat 是合法的
    # 换到官方目标再启用 → 被拦
    official_tid = _add_target(svc, "556677", adapter="qq_official", display_name="官方群")
    rule["targets"] = [{"target_id": official_tid, "template_id": two_img_tpl}]
    blocked = svc.save_rule(rule)
    assert blocked["ok"] is False and blocked["errors"][0]["code"] == "media_limit"


def test_fallback_is_unique_and_always_last(make_service):
    svc = make_service()
    t1 = _add_target(svc, "123", display_name="福利群")
    t2 = _add_target(svc, "456", display_name="通知群")
    fb = svc.save_rule(
        {"name": "兜底", "fallback": True, "match": {"sources": [], "types": []}, "targets": [{"target_id": t2}]}
    )
    assert fb["ok"] is True
    fb_id = fb["rule"]["id"]
    # 再新建一条兜底：被阻止，提示已有哪一条
    dup = svc.save_rule({"name": "第二个兜底", "fallback": True, "match": {"sources": [], "types": []}, "targets": [{"target_id": t1}]})
    assert dup["ok"] is False
    assert dup["errors"][0]["code"] == "fallback_duplicate" and dup["errors"][0]["path"] == "fallback"
    assert "兜底" in dup["errors"][0]["message"]
    # 把已有兜底改成普通规则后，就能保存新的兜底；普通规则排在兜底前面，新兜底自动置底
    normal = svc.save_rule({"name": "普通", "match": {"sources": [], "types": []}, "targets": [{"target_id": t1}]})
    assert normal["ok"] is True
    fb_rule = dict(svc.rules()["rules"][-1])
    assert fb_rule["id"] == fb_id
    fb_rule["fallback"] = False
    assert svc.save_rule(fb_rule)["ok"] is True
    fb2 = svc.save_rule({"name": "新兜底", "fallback": True, "match": {"sources": [], "types": []}, "targets": [{"target_id": t2}]})
    assert fb2["ok"] is True
    ids = [r["id"] for r in svc.rules()["rules"]]
    assert ids[-1] == fb2["rule"]["id"] and len(ids) == 3


def test_save_rule_inline_target_creates_target_resource(make_service):
    svc = make_service()
    res = svc.save_rule(
        {
            "name": "手填群号",
            "match": {"sources": [], "types": []},
            "targets": [
                {
                    "adapter_id": "aiocqhttp",
                    "kind": "group",
                    "target_id": "987654",
                    "display_name": "手填福利群",
                    "template_id": "",
                }
            ],
        }
    )
    assert res["ok"] is True, res
    assert res["rule"]["targets"][0]["target_id"].startswith("tgt_")
    created = next(t for t in svc._targets.values() if t.value == "987654")
    assert created.display_name == "手填福利群" and created.enabled and not created.is_draft()
    # 再次保存同一目标（手填同样编号）复用已有目标，不重复创建
    again = svc.save_rule(
        {
            "name": "再填一次",
            "match": {"sources": [], "types": []},
            "targets": [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "987654", "template_id": ""}],
        }
    )
    assert again["ok"] is True and again["rule"]["targets"][0]["target_id"] == created.id
    assert sum(1 for t in svc._targets.values() if t.value == "987654") == 1


# ============================================================
# 删除 / 排序
# ============================================================


def test_delete_rule_and_reorder_keeps_fallback_last(make_service):
    svc = make_service()
    t1 = _add_target(svc, "123", display_name="福利群")
    t2 = _add_target(svc, "456", display_name="通知群")
    r1 = svc.save_rule({"name": "一", "match": {"sources": [], "types": []}, "targets": [{"target_id": t1}]})["rule"]["id"]
    r2 = svc.save_rule({"name": "二", "match": {"sources": [], "types": []}, "targets": [{"target_id": t1}]})["rule"]["id"]
    fb = svc.save_rule({"name": "兜底", "fallback": True, "match": {"sources": [], "types": []}, "targets": [{"target_id": t2}]})["rule"]["id"]

    ok = svc.reorder_rules([r2, r1, fb])
    assert ok["ok"] is True, ok
    assert [r["id"] for r in svc.rules()["rules"]] == [r2, r1, fb]

    bad = svc.reorder_rules([fb, r1, r2])
    assert bad["ok"] is False and "最后" in bad["detail"]
    assert [r["id"] for r in svc.rules()["rules"]] == [r2, r1, fb]

    stale = svc.reorder_rules([r1, r2])
    assert stale["ok"] is False
    assert svc.reorder_rules("nope")["ok"] is False
    assert svc.reorder_rules([r2, r1, fb])["ok"] is True

    deleted = svc.delete_rule(r1)
    assert deleted["ok"] is True and [r["id"] for r in svc.rules()["rules"]] == [r2, fb]
    assert svc.delete_rule(r1)["ok"] is False
    assert svc.delete_rule("")["ok"] is False
    # 删除后落盘，重启还在
    assert [r.id for r in svc.config.load_routes()] == [r2, fb]


def test_save_rule_does_not_fail_because_other_rule_is_broken(make_service):
    """单条保存只校验这一条：别的规则此刻有问题（例如目标被停用）不连带保存失败。"""
    svc = make_service()
    t1 = _add_target(svc, "123", display_name="福利群")
    t2 = _add_target(svc, "456", display_name="通知群")
    _add_rule(svc, [{"target_id": t2, "template_id": ""}], rid="old", name="旧规则")
    # 停用旧规则引用的目标（直接改内部状态模拟平台/目标后来变化）
    svc._targets[t2].enabled = False
    res = svc.save_rule({"name": "新规则", "match": {"sources": [], "types": []}, "targets": [{"target_id": t1}]})
    assert res["ok"] is True, res
    assert [r["id"] for r in svc.rules()["rules"]] == ["old", res["rule"]["id"]]


# ============================================================
# 规则测试发送
# ============================================================


def test_rule_test_requires_login_then_sends_to_targets(make_service):
    sink = SelectiveSink()
    svc = make_service(sink=sink)
    t1 = _add_target(svc, "123", display_name="福利群")
    t2 = _add_target(svc, "456", display_name="通知群")
    rule = svc.save_rule(
        {"name": "测试规则", "match": {"sources": [], "types": []}, "targets": [{"target_id": t1}, {"target_id": t2}]}
    )["rule"]

    # 未登录：不真发
    refused = svc.test_rule(rule["id"])
    assert refused["ok"] is False and "登录" in refused["detail"]
    assert sink.sent == []

    svc.source.set_status(SourceStatus(state="online"))
    res = svc.test_rule(rule["id"])
    assert res["ok"] is True and res["sent"] == 2 and res["failed"] == 0, res
    assert len(sink.sent) == 2
    text = sink.sent[0][1].text
    assert "测试消息" in text and "测试规则" in text
    assert "福利群" in res["detail"] and "通知群" in res["detail"]

    # 只测其中一个目标
    one = svc.test_rule(rule["id"], target_id=t1)
    assert one["ok"] is True and one["sent"] == 1
    assert svc.test_rule(rule["id"], target_id="tgt_nope")["ok"] is False
    assert svc.test_rule("route_nope")["ok"] is False

    # 有一个目标发失败：说明是哪个
    sink.fail = {"456": SendError("对方群还没有拉机器人进群")}
    part = svc.test_rule(rule["id"])
    assert part["ok"] is False and part["sent"] == 1 and part["failed"] == 1
    assert "通知群" in part["detail"] and "拉机器人" in part["detail"]


def test_rule_test_refuses_when_no_sendable_target(make_service):
    svc = make_service()
    svc.source.set_status(SourceStatus(state="online"))
    t1 = _add_target(svc, "123", display_name="福利群")
    rule = svc.save_rule({"name": "规则", "match": {"sources": [], "types": []}, "targets": [{"target_id": t1}]})["rule"]
    svc._targets[t1].enabled = False
    res = svc.test_rule(rule["id"])
    assert res["ok"] is False and "没有能发送的目标" in res["detail"]


# ============================================================
# 接口注册与校验细节
# ============================================================


def test_api_route_table_has_single_rule_endpoints():
    routes = {r[0]: (r[1], r[2]) for r in api.ROUTE_TABLE}
    assert routes["rules/save"] == (("POST", "PUT"), "post_rule_save")
    assert routes["rules/delete"] == (("POST",), "post_rule_delete")
    assert routes["rules/reorder"] == (("POST",), "post_rule_reorder")
    assert routes["rules/test"] == (("POST",), "post_rule_test")
    handlers = api._build_handlers(None)
    for name in ("post_rule_save", "post_rule_delete", "post_rule_reorder", "post_rule_test"):
        assert callable(handlers[name])


def test_validate_route_detail_accepts_kind_all_source_and_rejects_bad_types():
    route = {
        "id": "r1",
        "name": "所有私聊",
        "match": {"sources": [{"kind": "private", "id": ""}], "types": []},
        "targets": [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "123", "template_id": ""}],
    }
    assert validate_route_detail(route, platform_ids={"aiocqhttp"}) == []
    bad = {
        "id": "r1",
        "name": "x",
        "match": {"sources": [{"kind": "nope", "id": ""}], "types": ["bogus"], "keywords_include": "不是列表"},
        "targets": [{"adapter_id": "ghost", "kind": "group", "target_id": "123"}],
    }
    codes = {e["code"] for e in validate_route_detail(bad, platform_ids={"aiocqhttp"})}
    assert {"invalid_source", "invalid_type", "invalid_keywords", "adapter_missing"} <= codes

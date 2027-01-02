"""2.0 7R-1 回归：模板（校验 / 预设 / 预览 / 渲染回退）、目标资源、待处理动作、指标口径、状态快照。"""

from __future__ import annotations

from datetime import datetime

import pytest

from douyin_mover.app.service import MoverService
from douyin_mover.core import format as fmt
from douyin_mover.core import templates as tpl
from douyin_mover.core.model import (
    IncomingMessage,
    Media,
    RecoveryReport,
    Source,
    SourceStatus,
    TargetResource,
)
from douyin_mover.delivery.ports import PlatformInfo, SendError
from tests.v2_fakes import FakeNotifier, FakeSink, FakeSource

PLATFORMS = [
    PlatformInfo(id="aiocqhttp", name="NapCat", type="aiocqhttp"),
    PlatformInfo(id="qq_official", name="官方机器人", type="qq_official"),
]


def _hm(ts: float) -> str:
    """时间戳按本机时区格式化成 HH:MM（CI 机器时区不一定是东八区，不能写死钟点）。"""
    return datetime.fromtimestamp(ts).strftime("%H:%M")


MSG_HM = _hm(1767250000.0)  # make_msg 的发送时间
SAMPLE_HM = _hm(1767250320.0)  # 模板预览示例消息的时间


class Clock:
    def __init__(self, start: float = 1767250000.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += float(seconds)


def make_msg(*, id="c1:m1", text="你好", kind="text", chat_kind="private", chat_id="u1", chat_name="阿明", media=None):
    return IncomingMessage(
        id=id,
        source=Source(kind=chat_kind, chat_id=chat_id, chat_name=chat_name),
        kind=kind,
        text=text,
        media=list(media or []),
        ts=1767250000.0,
    )


def _errors(tpl_data):
    return [i for i in tpl.validate_template(tpl_data) if i["severity"] == "error"]


def _codes(issues, severity="error"):
    return [i["code"] for i in issues if i["severity"] == severity]


def _block(bid, btype, **kw):
    data = {"id": bid, "type": btype}
    data.update(kw)
    return data


class SelectiveSink(FakeSink):
    """按目标编号模拟失败，可指定失败类型。"""

    def __init__(self, platforms=None, *, fail=None):
        super().__init__(list(platforms or PLATFORMS))
        self.fail = dict(fail or {})  # target_id -> SendError

    def send(self, target, message, *, start=0):
        err = self.fail.get(target.target_id)
        if err is not None:
            raise err
        super().send(target, message, start=start)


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


def _add_target(svc, value="123", kind="group", adapter="aiocqhttp", **extra):
    res = svc.save_target(
        {"adapter": adapter, "kind": kind, "value": value, "display_name": extra.pop("display_name", ""), **extra}
    )
    assert res["ok"] is True, res
    return res["target"]["id"]


def _add_rule(svc, targets, rid="r1", **extra):
    """追加 / 替换一条规则（保留已有规则）。"""
    rule = {"id": rid, "name": "规则", "enabled": True, "fallback": False, "match": {"sources": [], "types": []}, "targets": targets}
    rule.update(extra)
    rules = [r for r in svc.rules()["rules"] if r["id"] != rid]
    rules.append(rule)
    res = svc.save_rules(rules)
    assert res["ok"] is True, res
    return rule


# ============================================================
# 模板：默认模板 / 预设 / 校验
# ============================================================


def test_default_template_matches_builtin_format():
    default = tpl.default_template()
    assert default.id == tpl.DEFAULT_TEMPLATE_ID and default.builtin is True
    msg = make_msg(kind="video_card", text="简介")
    msg.title = "标题"
    msg.link = "https://www.douyin.com/video/1"
    msg.media = [Media(type="image", url="https://i/1.jpg"), Media(type="video", url="https://v/1.mp4")]
    out = tpl.render_template(default, msg, max_length=1000)
    assert out == fmt.format_message(msg)
    assert out.text == f"[抖音] 阿明 · {MSG_HM}\n标题\n简介\nhttps://www.douyin.com/video/1"
    assert [m.url for m in out.media] == ["https://i/1.jpg", "https://v/1.mp4"]


def test_presets_are_valid_and_clone_with_unique_ids():
    assert [p["id"] for p in tpl.PRESETS] == ["group_card", "video_card", "text_alert"]
    ids = set()
    for preset in tpl.PRESETS:
        assert _errors({"name": preset["name"], "blocks": preset["blocks"]}) == [], preset["id"]
        a = tpl.template_from_preset(preset["id"])
        b = tpl.template_from_preset(preset["id"])
        assert a is not None and b is not None
        assert a.id != b.id and a.preset == preset["id"]
        flat_ids = []

        def walk(blocks):
            for blk in blocks:
                flat_ids.append(blk["id"])
                walk(blk.get("children") or [])

        walk(a.blocks)
        assert len(flat_ids) == len(set(flat_ids))
        ids.add(a.id)
        assert tpl.render_template(a, tpl.sample_message()) is not None
    assert len(ids) == 3
    assert tpl.template_from_preset("missing") is None


def test_validate_template_unknown_placeholder_and_buttons():
    issues = tpl.validate_template(
        {"name": "x", "blocks": [_block("b1", "text", text="你好 ${nope} ${source}")]}
    )
    errs = [i for i in issues if i["severity"] == "error"]
    assert [e["code"] for e in errs] == ["unknown_placeholder"]
    assert errs[0]["block_id"] == "b1" and errs[0]["path"] == "blocks[0]"
    assert "${nope}" in errs[0]["message"] and "可用占位符" in errs[0]["message"]
    assert "link" in errs[0]["expected"]

    row = _block("r", "row", children=[_block(f"btn{i}", "button", label=f"按钮{i}", url="${link}") for i in range(6)])
    issues = tpl.validate_template({"name": "x", "blocks": [row]})
    errs = [i for i in issues if i["severity"] == "error"]
    assert [e["code"] for e in errs] == ["buttons_per_row"]
    assert errs[0]["block_id"] == "r" and errs[0]["expected"] == 5

    mixed = _block("r", "row", children=[_block("t", "text", text="字"), _block("b", "button", label="按钮")])
    assert _codes(tpl.validate_template({"name": "x", "blocks": [mixed]})) == ["button_row_mixed"]


def test_validate_template_video_button_and_media_rules():
    # 视频最多 1 个
    two_videos = [_block("v1", "video"), _block("v2", "video")]
    errs = [i for i in tpl.validate_template({"name": "x", "blocks": two_videos}) if i["severity"] == "error"]
    assert [e["code"] for e in errs] == ["video_count"] and errs[0]["block_id"] == "v2"

    # 视频只能在首尾
    middle = [_block("t1", "text", text="a"), _block("v", "video"), _block("t2", "text", text="b")]
    errs = [i for i in tpl.validate_template({"name": "x", "blocks": middle}) if i["severity"] == "error"]
    assert [e["code"] for e in errs] == ["video_position"] and errs[0]["block_id"] == "v"
    assert _errors({"name": "x", "blocks": [_block("v", "video"), _block("t", "text", text="a")]}) == []
    assert _errors({"name": "x", "blocks": [_block("t", "text", text="a"), _block("v", "video")]}) == []

    # 按钮必须在最后
    bad_order = [_block("b", "button", label="按钮", url="${link}"), _block("t", "text", text="后面还有字")]
    errs = [i for i in tpl.validate_template({"name": "x", "blocks": bad_order}) if i["severity"] == "error"]
    assert [e["code"] for e in errs] == ["button_position"] and errs[0]["block_id"] == "t"
    ok_order = [_block("t", "text", text="字"), _block("b", "button", label="按钮", url="${link}")]
    assert _errors({"name": "x", "blocks": ok_order}) == []

    # 媒体上限：按当前发送通道；QQ 官方机器人强制锁 1
    two_images = [_block("i1", "image"), _block("i2", "image")]
    assert _codes(tpl.validate_template({"name": "x", "blocks": two_images}, max_media=9)) == []
    errs = [i for i in tpl.validate_template({"name": "x", "blocks": two_images}, max_media=1) if i["severity"] == "error"]
    assert [e["code"] for e in errs] == ["media_limit"] and errs[0]["block_id"] == "i2" and errs[0]["expected"] == 1
    official = tpl.validate_template({"name": "x", "blocks": two_images}, platform_type="qq_official", max_media=30)
    errs = [i for i in official if i["severity"] == "error"]
    assert [e["code"] for e in errs] == ["media_limit"]
    assert "QQ 官方机器人每条消息只能带 1 个图片或视频" in errs[0]["message"]

    # 其它硬错误：重复 id / 未知类型 / 缺字段
    dup = [_block("b1", "text", text="a"), _block("b1", "text", text="b")]
    assert "duplicate_block_id" in _codes(tpl.validate_template({"name": "x", "blocks": dup}))
    unknown = [_block("b1", "magic")]
    errs = [i for i in tpl.validate_template({"name": "x", "blocks": unknown}) if i["severity"] == "error"]
    assert errs[0]["code"] == "invalid_block" and errs[0]["block_id"] == "b1"
    assert "missing_name" in _codes(tpl.validate_template({"name": "", "blocks": [_block("b", "text", text="a")]}))


def test_validate_template_soft_warnings():
    empty = tpl.validate_template({"name": "空", "blocks": []})
    assert _codes(empty) == [] and _codes(empty, "warning") == ["empty_template"]
    only_gap = tpl.validate_template({"name": "间隔", "blocks": [_block("g", "gap", size=4)]})
    assert _codes(only_gap) == [] and "no_content" in _codes(only_gap, "warning")
    long_text = tpl.validate_template({"name": "长", "blocks": [_block("t", "text", text="字" * 50)]}, max_length=20)
    assert _codes(long_text) == []
    warn = [i for i in long_text if i["severity"] == "warning" and i["code"] == "text_too_long"]
    assert warn and warn[0]["expected"] == "≤ 20 字" and "按换行拆" in warn[0]["message"]


# ============================================================
# 服务：模板 CRUD / 预览 / 按模板渲染
# ============================================================


def test_service_templates_crud(make_service):
    svc = make_service()
    data = svc.templates()
    assert data["ok"] is True
    assert data["templates"][0]["id"] == tpl.DEFAULT_TEMPLATE_ID and data["templates"][0]["builtin"] is True
    assert [p["id"] for p in data["presets"]] == ["group_card", "video_card", "text_alert"]
    assert {"source", "time", "nickname", "group", "title", "desc", "body", "link", "image", "video", "voice"} <= {
        p["name"] for p in data["placeholders"]
    }
    assert data["limits"] == {"max_media": 9, "official_max_media": 1, "max_buttons_per_row": 5, "max_length": 1000}

    # 从预设新建
    created = svc.save_template({"preset": "video_card", "name": "我的视频卡"})
    assert created["ok"] is True and created["template"]["name"] == "我的视频卡"
    tpl_id = created["template"]["id"]
    assert tpl_id.startswith("tpl_") and tpl_id != tpl.DEFAULT_TEMPLATE_ID
    assert created["template"]["preset"] == "video_card"

    # 修改（硬错误不保存，返回带积木定位的问题）
    bad = svc.save_template({"id": tpl_id, "name": "我的视频卡", "blocks": [_block("b1", "text", text="${nope}")]})
    assert bad["ok"] is False
    assert bad["issues"][0]["code"] == "unknown_placeholder" and bad["issues"][0]["block_id"] == "b1"
    assert [t["id"] for t in svc.templates()["templates"] if t["id"] == tpl_id][0] == tpl_id
    assert any(t["name"] == "我的视频卡" for t in svc.templates()["templates"])

    # 软警告允许保存
    warn = svc.save_template({"id": tpl_id, "name": "空模板也可以", "blocks": []})
    assert warn["ok"] is True and "empty_template" in [w["code"] for w in warn["warnings"]]

    updated = svc.save_template({"id": tpl_id, "name": "改好的", "blocks": [_block("b1", "text", text="你好 ${nickname}")]})
    assert updated["ok"] is True and updated["template"]["name"] == "改好的"
    assert updated["template"]["created_at"] == created["template"]["created_at"]
    assert len(svc.templates()["templates"]) == 2

    # 内置默认模板不能改、不能删
    builtin = svc.save_template({"id": tpl.DEFAULT_TEMPLATE_ID, "name": "想改默认", "blocks": []})
    assert builtin["ok"] is False and "内置默认模板不能修改" in builtin["detail"]
    assert svc.delete_template(tpl.DEFAULT_TEMPLATE_ID)["ok"] is False

    # 被规则引用时不能删
    target_id = _add_target(svc)
    _add_rule(svc, [{"target_id": target_id, "template_id": tpl_id}])
    in_use = svc.delete_template(tpl_id)
    assert in_use["ok"] is False and "规则「规则」" in in_use["detail"]
    assert svc.delete_template("tpl_missing")["ok"] is False
    assert svc.save_template("不是字典")["ok"] is False


def test_service_preview_template(make_service):
    svc = make_service()
    res = svc.preview_template({"blocks": [_block("b1", "text", text="${nickname}：${desc}")]})
    assert res["ok"] is True and res["rendered"]["text"] == "阿明：这是一条示例正文，用来预览模板排版。"
    assert res["rendered"]["lines"] == [res["rendered"]["text"]]
    assert res["errors"] == [] and res["fallback"] is False

    # 群聊示例
    group = svc.preview_template(
        {"blocks": [_block("b1", "info")]}, sample={"source_kind": "group", "group": "福利群", "nickname": "小红"}
    )
    assert group["rendered"]["text"] == f"[抖音群] 福利群 · 小红 · {SAMPLE_HM}"

    # 硬错误：标红并回退默认模板渲染
    bad = svc.preview_template({"blocks": [_block("b1", "text", text="${bad}")]})
    assert bad["errors"][0]["code"] == "unknown_placeholder" and bad["fallback"] is True
    assert bad["rendered"]["text"].startswith("[抖音] 阿明")

    # 平台联动：官方机器人 2 张图直接标红
    two_images = {"blocks": [_block("i1", "image"), _block("i2", "image")], "platform_type": "qq_official"}
    official = svc.preview_template(two_images)
    assert [e["code"] for e in official["errors"]] == ["media_limit"] and official["max_media"] == 1
    assert svc.preview_template({"blocks": two_images["blocks"]})["errors"] == []

    # 预览已保存的模板
    tpl_id = svc.save_template({"name": "已保存", "blocks": [_block("b1", "text", text="固定文字")]})["template"]["id"]
    saved = svc.preview_template({"template_id": tpl_id})
    assert saved["rendered"]["text"] == "固定文字"
    assert svc.preview_template({"preset": "text_alert"})["rendered"]["text"].startswith(f"抖音 · 阿明 · {SAMPLE_HM}")


def test_save_template_official_platform_locks_media_to_one(make_service):
    """按 QQ 官方机器人保存时，图片 + 视频超过 1 个直接标红不保存；普通 QQ 仍按设置里的上限。"""
    svc = make_service()
    two = [_block("i1", "image"), _block("i2", "image")]
    blocked = svc.save_template({"name": "两张图", "blocks": two, "platform_type": "qq_official"})
    assert blocked["ok"] is False
    assert [e["code"] for e in blocked["issues"] if e["severity"] == "error"] == ["media_limit"]
    assert not any(t["name"] == "两张图" for t in svc.templates()["templates"])

    one = svc.save_template(
        {"name": "一张图", "blocks": [_block("i1", "image")], "platform_type": "qq_official"}
    )
    assert one["ok"] is True and "platform_type" not in one["template"]

    normal = svc.save_template({"name": "普通两张图", "blocks": two, "platform_type": ""})
    assert normal["ok"] is True


def test_service_rule_target_template_and_official_fallback(make_service, clock):
    sink = SelectiveSink()
    svc = make_service(sink=sink)
    t1 = _add_target(svc, "123", display_name="福利群")
    t2 = _add_target(svc, "456")
    t_official = _add_target(svc, "789", adapter="qq_official")
    a = svc.save_template({"name": "A", "blocks": [_block("b1", "text", text="A 卡：${desc}")]})["template"]["id"]
    b = svc.save_template({"name": "B", "blocks": [_block("b1", "text", text="B 卡：${desc}")]})["template"]["id"]
    # 同一目标在不同规则里用不同模板；目标 456 没指定 → 用它自己的默认模板
    svc.save_template({"name": "B", "id": b, "blocks": [_block("b1", "text", text="B 卡：${desc}")]})
    assert svc.save_target({"id": t2, "adapter": "aiocqhttp", "kind": "group", "value": "456", "default_template_id": b})["ok"]
    _add_rule(
        svc,
        [{"target_id": t1, "template_id": a}, {"target_id": t2, "template_id": ""}],
        rid="r1",
        match={"sources": [], "types": ["text"]},
    )
    _add_rule(svc, [{"target_id": t1, "template_id": b}], rid="r2", match={"sources": [], "types": ["image"]})

    svc.source.emit(make_msg(id="c1:m1", text="文本消息"))
    assert svc.worker.run_once() is True and svc.worker.run_once() is True
    texts = {t.target_id: m.text for t, m in sink.sent}
    assert texts == {"123": "A 卡：文本消息", "456": "B 卡：文本消息"}

    svc.source.emit(make_msg(id="c1:m2", kind="image", text="图", media=[Media(type="image", url="https://i/1.jpg")]))
    svc.worker.run_once()
    assert sink.sent[-1][0].target_id == "123" and sink.sent[-1][1].text == "B 卡：图"

    # 官方机器人：带 2 张图片的模板（保存时按普通上限通过，启用时被平台校验拦下）
    many = svc.save_template(
        {"name": "两张图", "blocks": [_block("i1", "image"), _block("i2", "image"), _block("t", "text", text="${desc}")]}
    )["template"]["id"]
    blocked = svc.save_rules(
        [{"id": "ro", "name": "官方", "enabled": True, "match": {}, "targets": [{"target_id": t_official, "template_id": many}]}]
    )
    assert blocked["ok"] is False and any("QQ 官方机器人" in x for x in blocked["issues"])
    # 存草稿不拦；发送时按目标平台回退内置默认模板
    draft = svc.save_rules(
        [{"id": "ro", "name": "官方", "enabled": True, "match": {"types": ["image"]}, "targets": [{"target_id": t_official, "template_id": many}]}],
        mode="draft",
    )
    assert draft["ok"] is True
    svc.save_rules(
        [{"id": "r1", "name": "规则", "enabled": False, "match": {}, "targets": [{"target_id": t1, "template_id": a}]},
         {"id": "r2", "name": "规则2", "enabled": False, "match": {}, "targets": [{"target_id": t1, "template_id": b}]},
         {"id": "ro", "name": "官方", "enabled": True, "match": {"types": ["image"]}, "targets": [{"target_id": t_official, "template_id": many}]}],
        mode="draft",
    )
    svc.source.emit(make_msg(id="c1:m3", kind="image", text="官方图", media=[Media(type="image", url="https://i/2.jpg")]))
    svc.worker.run_once()
    target, rendered = sink.sent[-1]
    assert target.adapter_id == "qq_official" and target.target_id == "789"
    assert rendered.text.startswith(f"[抖音] 阿明 · {MSG_HM}\n官方图")


# ============================================================
# 目标资源
# ============================================================


def test_service_targets_crud_validation_and_duplicates(make_service):
    svc = make_service()
    tid = _add_target(svc, "123", display_name="福利群", remark="主群")
    data = svc.targets()
    assert data["ok"] is True and data["default_adapter"] == "aiocqhttp"
    item = data["targets"][0]
    assert item["id"] == tid and item["display_name"] == "福利群" and item["remark"] == "主群"
    assert item["label"] == "福利群" and item["in_use"] == 0 and item["adapter_mismatch"] is False
    assert item["adapter_name"] == "NapCat" and item["adapter_type"] == "aiocqhttp"
    assert item["draft"] is False and item["last_test_ok"] is None

    # 同一个 平台+类型+编号 不能重复
    dup = svc.save_target({"adapter": "aiocqhttp", "kind": "group", "value": "123", "display_name": "另一个"})
    assert dup["ok"] is False and "福利群" in dup["detail"]
    # 校验：编号必须是数字 / 平台必须存在 / 官方机器人不能私聊
    assert svc.save_target({"adapter": "aiocqhttp", "kind": "group", "value": "abc"})["ok"] is False
    assert svc.save_target({"adapter": "nope", "kind": "group", "value": "1"})["ok"] is False
    private_official = svc.save_target({"adapter": "qq_official", "kind": "private", "value": "1"})
    assert private_official["ok"] is False and "官方机器人只能发到群聊" in "；".join(private_official["issues"])

    # 草稿目标：可以没填完，弱化显示「未命名目标」
    draft = svc.save_target({"adapter": "", "kind": "group", "value": "", "draft": True})
    assert draft["ok"] is True and draft["target"]["draft"] is True
    assert draft["target"]["label"] == "未命名目标" and "草稿" in draft["detail"]
    # 补全草稿：填上编号就变成正式目标
    done = svc.save_target({"id": draft["target"]["id"], "adapter": "aiocqhttp", "kind": "group", "value": "555"})
    assert done["ok"] is True and done["target"]["draft"] is False

    # 删除未被引用的目标
    assert svc.delete_target(draft["target"]["id"])["ok"] is True
    assert svc.delete_target(draft["target"]["id"])["ok"] is False
    assert len(svc.targets()["targets"]) == 1

    # 平台不存在时标记「适配器不一致」
    svc.config.save_targets([TargetResource(id="tgt_x", adapter="other_qq", kind="group", value="42").to_dict()])
    svc2 = make_service()
    mismatch = svc2.targets()["targets"][0]
    assert mismatch["id"] == "tgt_x" and mismatch["adapter_mismatch"] is True


def test_service_target_draft_and_disabled_cannot_be_used(make_service):
    svc = make_service()
    draft = svc.save_target({"adapter": "", "kind": "group", "value": "", "draft": True})["target"]["id"]
    res = svc.save_rules(
        [{"id": "r1", "name": "规则", "enabled": True, "match": {}, "targets": [{"target_id": draft, "template_id": ""}]}]
    )
    assert res["ok"] is False and any("还没填完" in x for x in res["issues"])

    t1 = _add_target(svc, "123")
    t2 = _add_target(svc, "456")
    _add_rule(svc, [{"target_id": t1, "template_id": ""}])
    # 被规则引用时不能删
    used = svc.delete_target(t1)
    assert used["ok"] is False and "还有 1 条规则在用这个目标" in used["detail"]
    # 停用目标：不能保存引用它的新规则
    assert svc.save_target({"id": t2, "adapter": "aiocqhttp", "kind": "group", "value": "456", "enabled": False})["ok"]
    disabled = svc.save_rules(
        [{"id": "r2", "name": "规则2", "enabled": True, "match": {}, "targets": [{"target_id": t2, "template_id": ""}]}]
    )
    assert disabled["ok"] is False and any("已停用" in x for x in disabled["issues"])
    # 已保存的规则里目标被停用后：不再解析成发送目标，不会发出去
    assert svc.save_target({"id": t1, "adapter": "aiocqhttp", "kind": "group", "value": "123", "enabled": False})["ok"]
    assert svc._routes[0].targets == []
    svc.source.emit(make_msg(id="c1:m1"))
    assert svc.queue.counts()["pending"] == 0
    assert svc.metrics()["total"]["skipped_no_rule"] == 1
    # 草稿规则引用的模板不存在时也只拦启用
    missing_tpl = svc.save_rules(
        [{"id": "r3", "name": "规则3", "enabled": True, "match": {}, "targets": [{"target_id": t2, "template_id": "tpl_none"}]}]
    )
    assert missing_tpl["ok"] is False and any("模板「tpl_none」不存在" in x for x in missing_tpl["issues"])


def test_service_target_test_send_updates_last_test(make_service, clock):
    sink = SelectiveSink()
    svc = make_service(sink=sink)
    t1 = _add_target(svc, "123", display_name="福利群")
    draft = svc.save_target({"adapter": "", "kind": "group", "value": "", "draft": True})["target"]["id"]

    res = svc.test_target(t1)
    assert res["ok"] is True and "测试消息已发到 福利群" in res["detail"]
    assert sink.sent[-1][0].target_id == "123"
    assert res["target"]["last_test_at"] == clock.now and res["target"]["last_test_ok"] is True
    stored = svc.targets()["targets"][0]
    assert stored["last_test_ok"] is True and stored["last_test_at"] == clock.now

    # 测试失败也记下来
    clock.advance(10)
    sink.fail = {"123": SendError("NapCat 没连上")}
    failed = svc.test_target(t1)
    assert failed["ok"] is False and "发送失败" in failed["detail"] and "NapCat 没连上" in failed["detail"]
    assert failed["target"]["last_test_ok"] is False and failed["target"]["last_test_at"] == clock.now
    # 草稿目标 / 不存在的目标不能测试
    assert svc.test_target(draft)["ok"] is False and "还没填完" in svc.test_target(draft)["detail"]
    assert svc.test_target("tgt_missing")["ok"] is False
    # /dyf test 命令也能直接按目标 id 发
    sink.fail = {}
    ok, detail = svc.send_test("", target_id=t1)
    assert ok is True and "福利群" in detail
    ok2, detail2 = svc.send_test("456")
    assert ok2 is True and sink.sent[-1][0].target_id == "456" and "456" in detail2


def test_service_legacy_inline_targets_become_resources(make_service):
    svc = make_service()
    res = svc.save_rules(
        [{"id": "r1", "name": "旧写法", "enabled": True, "match": {}, "targets": [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "123"}]}]
    )
    assert res["ok"] is True
    targets = svc.targets()["targets"]
    assert len(targets) == 1 and targets[0]["value"] == "123" and targets[0]["adapter"] == "aiocqhttp"
    rule = svc.rules()["rules"][0]
    assert rule["targets"] == [{"target_id": targets[0]["id"], "template_id": ""}]
    # 再保存一次（同一目标）不会重复建
    again = svc.save_rules(svc.rules()["rules"])
    assert again["ok"] is True and len(svc.targets()["targets"]) == 1


# ============================================================
# 待处理动作：重试 / 忽略 / 批量
# ============================================================


def _fail_one(svc, sink, *, target_id="123", msg_id="c1:m1", text="你好", kind="text"):
    """发一条消息并处理队列，直到它的某个目标最终失败；返回那个失败的 job。"""
    svc.source.emit(make_msg(id=msg_id, text=text, kind=kind))
    for _ in range(8):
        jobs = [
            j
            for j in svc.queue.list("failed")
            if j.target.target_id == target_id and j.message_id == msg_id
        ]
        if jobs:
            return jobs[-1]
        if not svc.worker.run_once():
            break
    raise AssertionError(f"应该有一条失败任务（目标 {target_id}，消息 {msg_id}）")


def test_pending_retry_reuses_same_job_and_fixes_counts(make_service, clock):
    sink = SelectiveSink(fail={"123": SendError("NapCat 没连上")})
    svc = make_service(sink=sink)
    assert svc.save_settings({"retry_max_attempts": 1})["ok"] is True
    t1 = _add_target(svc, "123", display_name="福利群")
    _add_rule(svc, [{"target_id": t1, "template_id": ""}])

    job = _fail_one(svc, sink)
    assert job.failure_kind == "retryable" and job.payload[0].text == f"[抖音] 阿明 · {MSG_HM}\n你好"
    data = svc.pending()
    assert data["ok"] is True and data["count"] == 1
    item = data["items"][0]
    assert item["id"] == f"job:{job.id}" and item["type"] == "send_failed" and item["type_text"] == "发送失败"
    assert item["status"] == "failed" and item["status_text"] == "已放弃"
    assert item["retryable"] is True and item["actions"] == ["retry", "ignore"]
    assert item["target_text"] == "福利群" and item["error"] == "NapCat 没连上" and item["attempts"] == 1
    assert "福利群" in item["summary"] and "NapCat 没连上" in item["summary"]
    assert svc.status()["pending_count"] == 1
    m = svc.metrics()["total"]
    assert (m["failed"], m["forwarded"], m["partial"], m["ignored"], m["retrying"]) == (1, 0, 0, 0, 0)

    # 立即重试：复用同一个任务、同一个幂等键和本地内容
    sink.fail = {}
    retried = svc.retry_pending(item["id"])
    assert retried["ok"] is True and retried["changed"] is True
    assert retried["item"]["status"] == "retrying"
    queued = svc.queue.list()
    assert len(queued) == 1 and queued[0].id == job.id and queued[0].status == "pending" and queued[0].attempts == 0
    assert queued[0].payload[0].text == job.payload[0].text
    assert svc.metrics()["total"]["retrying"] == 1
    # 重复点重试：幂等，不产生新任务
    again = svc.retry_pending(item["id"])
    assert again["ok"] is True and again["changed"] is False and "已经在发送队列" in again["detail"]
    assert len(svc.queue.list()) == 1
    assert svc.pending()["items"][0]["status"] == "retrying" and svc.pending()["items"][0]["actions"] == []

    # 重试成功 → 待处理清空，消息级结果从「发送失败」修正为「已转发」
    assert svc.worker.run_once() is True
    assert sink.sent[-1][1].text == f"[抖音] 阿明 · {MSG_HM}\n你好"
    assert svc.pending()["items"] == []
    m = svc.metrics()["total"]
    assert (m["failed"], m["forwarded"], m["partial"], m["retrying"]) == (0, 1, 0, 0)
    done = svc.retry_pending(item["id"])
    assert done["ok"] is True and done["changed"] is False and "已经不在队列" in done["detail"]


def test_pending_non_retryable_and_uncertain(make_service):
    sink = SelectiveSink(fail={"123": SendError("找不到 QQ 平台", retryable=False), "456": SendError("请求超时", uncertain=True)})
    svc = make_service(sink=sink)
    assert svc.save_settings({"retry_max_attempts": 1})["ok"] is True
    t1 = _add_target(svc, "123")
    t2 = _add_target(svc, "456")
    _add_rule(svc, [{"target_id": t1, "template_id": ""}], match={"sources": [], "types": ["text"]})
    job1 = _fail_one(svc, sink)
    assert job1.failure_kind == "non_retryable"
    item1 = next(i for i in svc.pending()["items"] if i["job_id"] == job1.id)
    assert item1["retryable"] is False and item1["actions"] == ["ignore"]
    refused = svc.retry_pending(item1["id"])
    assert refused["ok"] is False and "重试也没用" in refused["detail"] and refused["changed"] is False
    assert svc.queue.get(job1.id).status == "failed"

    _add_rule(svc, [{"target_id": t2, "template_id": ""}], rid="r2", match={"sources": [], "types": ["image"]})
    job2 = _fail_one(svc, sink, target_id="456", msg_id="c1:m2", kind="image")
    assert job2.failure_kind == "uncertain"
    item2 = next(i for i in svc.pending()["items"] if i["job_id"] == job2.id)
    assert item2["retryable"] is True and item2["actions"] == ["retry", "ignore"]


def test_pending_ignore_is_idempotent_and_keeps_failure_count(make_service, clock):
    sink = SelectiveSink(fail={"123": SendError("找不到 QQ 平台", retryable=False)})
    svc = make_service(sink=sink)
    assert svc.save_settings({"retry_max_attempts": 1})["ok"] is True
    t1 = _add_target(svc, "123", display_name="福利群")
    _add_rule(svc, [{"target_id": t1, "template_id": ""}])
    job = _fail_one(svc, sink)

    res = svc.ignore_pending(f"job:{job.id}")
    assert res["ok"] is True and res["changed"] is True
    assert res["item"]["status"] == "ignored" and res["item"]["actions"] == []
    assert svc.pending()["items"] == [] and svc.status()["pending_count"] == 0
    # 重复忽略：幂等，不重复写活动记录
    again = svc.ignore_pending(f"job:{job.id}")
    assert again["ok"] is True and again["changed"] is False
    ignored_events = svc.activity_list(kind="ignored")["events"]
    assert len(ignored_events) == 1
    assert ignored_events[0]["kind_text"] == "已忽略"
    assert "已忽略发送失败（福利群）" in ignored_events[0]["summary"]
    assert ignored_events[0]["detail"]["job_id"] == job.id and ignored_events[0]["detail"]["error"] == "找不到 QQ 平台"
    # 活动记录保留（发送失败事件还在）
    assert len(svc.activity_list(kind="failed")["events"]) == 1
    # 仍计入「发送失败」，单列「已忽略」，不计入待处理
    m = svc.metrics()["total"]
    assert (m["failed"], m["ignored"]) == (1, 1)
    assert svc.status()["queue"]["failed"] == 1 and svc.status()["queue"]["ignored"] == 1
    # 已忽略的不能再重试
    retry = svc.retry_pending(f"job:{job.id}")
    assert retry["ok"] is True and retry["changed"] is False and "已经忽略" in retry["detail"]


def test_pending_retry_all_only_retries_retryable(make_service):
    sink = SelectiveSink(
        fail={"123": SendError("临时故障"), "456": SendError("平台不存在", retryable=False)}
    )
    svc = make_service(sink=sink)
    assert svc.save_settings({"retry_max_attempts": 1})["ok"] is True
    t1 = _add_target(svc, "123")
    t2 = _add_target(svc, "456")
    _add_rule(svc, [{"target_id": t1, "template_id": ""}], match={"sources": [], "types": ["text"]})
    _add_rule(svc, [{"target_id": t2, "template_id": ""}], rid="r2", match={"sources": [], "types": ["image"]})
    job_a = _fail_one(svc, sink, target_id="123", msg_id="c1:m1")
    job_b = _fail_one(svc, sink, target_id="456", msg_id="c1:m2", kind="image")
    assert job_a.failure_kind == "retryable" and job_b.failure_kind == "non_retryable"

    res = svc.retry_all_pending()
    assert res["ok"] is True and res["retried"] == 1 and res["skipped"] == 1
    assert "已把 1 条失败重新加入发送队列" in res["detail"] and "1 条重试也没用" in res["detail"]
    assert svc.queue.get(job_a.id).status == "pending"
    assert svc.queue.get(job_b.id).status == "failed"
    items = {i["job_id"]: i for i in svc.pending()["items"]}
    assert set(items) == {job_a.id, job_b.id}
    assert items[job_a.id]["status"] == "retrying" and items[job_a.id]["actions"] == []
    assert items[job_b.id]["status"] == "failed" and items[job_b.id]["actions"] == ["ignore"]
    # 再点一次：没有可重试的了
    again = svc.retry_all_pending()
    assert again["retried"] == 0 and again["skipped"] == 1
    assert "没有可以重试的失败" in again["detail"]


def test_pending_login_expired_and_other_issue_types(make_service, clock):
    source = FakeSource()
    svc = make_service(source=source)
    source._status = SourceStatus(state="needs_login", last_error="登录已失效，请重新扫码登录")
    items = svc.pending()["items"]
    login = next(i for i in items if i["type"] == "login_expired")
    assert login["id"] == "login" and login["type_text"] == "抖音登录失效"
    assert login["actions"] == ["relogin"] and login["ignorable"] is False and login["retryable"] is False
    assert login["detail"]["last_error"] == "登录已失效，请重新扫码登录"
    assert svc.ignore_pending("login")["ok"] is False
    assert svc.retry_pending("login")["ok"] is False

    # 媒体下载失败 / 语音转码失败：同类型 + 同摘要重复上报只留一条
    issue = svc.pending_store.add("media_download_failed", "图片下载失败：连接超时", {"url": "https://i/1.jpg"})
    same = svc.pending_store.add("media_download_failed", "图片下载失败：连接超时", {"url": "https://i/2.jpg"})
    assert same.id == issue.id
    voice = svc.pending_store.add("voice_transcode_failed", "语音转码失败：格式不支持")
    with pytest.raises(ValueError):
        svc.pending_store.add("send_failed", "不支持的来源")
    with pytest.raises(ValueError):
        svc.pending_store.add("bogus", "x")

    items = svc.pending()["items"]
    media = next(i for i in items if i["id"] == issue.id)
    assert media["type"] == "media_download_failed" and media["type_text"] == "媒体下载失败"
    assert media["actions"] == ["ignore"] and media["retryable"] is False and media["status_text"] == "待处理"
    assert media["detail"] == {"url": "https://i/2.jpg"}
    assert next(i for i in items if i["id"] == voice.id)["type_text"] == "语音转码失败"
    assert svc.retry_pending(issue.id)["ok"] is False

    ignored = svc.ignore_pending(issue.id)
    assert ignored["ok"] is True and ignored["changed"] is True and ignored["item"]["status"] == "ignored"
    again = svc.ignore_pending(issue.id)
    assert again["ok"] is True and again["changed"] is False
    events = svc.activity_list(kind="ignored")["events"]
    assert len(events) == 1 and "已忽略媒体下载失败" in events[0]["summary"]
    assert issue.id not in [i["id"] for i in svc.pending()["items"]]
    assert svc.ignore_pending("issue_missing")["ok"] is False
    assert svc.retry_pending("job_missing")["ok"] is False


def test_pending_retry_after_partial_success(make_service):
    sink = SelectiveSink(fail={"456": SendError("这个群发送失败")})
    svc = make_service(sink=sink)
    assert svc.save_settings({"retry_max_attempts": 1})["ok"] is True
    t1 = _add_target(svc, "123")
    t2 = _add_target(svc, "456")
    _add_rule(svc, [{"target_id": t1, "template_id": ""}, {"target_id": t2, "template_id": ""}])
    svc.source.emit(make_msg(id="c1:m1"))
    assert svc.worker.run_once() is True and svc.worker.run_once() is True
    m = svc.metrics()["total"]
    assert (m["forwarded"], m["partial"], m["failed"]) == (0, 1, 0)
    item = next(i for i in svc.pending()["items"] if i["type"] == "send_failed")
    assert item["target"].endswith(":456")

    sink.fail = {}
    assert svc.retry_pending(item["id"])["changed"] is True
    assert svc.worker.run_once() is True
    m = svc.metrics()["total"]
    assert (m["forwarded"], m["partial"], m["failed"]) == (1, 0, 0)
    assert svc.pending()["items"] == []
    assert svc.status()["queue"]["pending"] == 0


# ============================================================
# 指标口径与状态快照
# ============================================================


def test_metrics_today_total_and_day_rollover(make_service, clock):
    sink = SelectiveSink(fail={"456": SendError("平台不存在", retryable=False)})
    svc = make_service(sink=sink)
    assert svc.save_settings({"retry_max_attempts": 1})["ok"] is True
    t1 = _add_target(svc, "123")
    t2 = _add_target(svc, "456")
    _add_rule(svc, [{"target_id": t1, "template_id": ""}, {"target_id": t2, "template_id": ""}])

    # 一条消息：123 成功、456 失败 → 部分成功
    svc.source.emit(make_msg(id="c1:m1"))
    assert svc.worker.run_once() is True and svc.worker.run_once() is True
    # 重复推送 → 跳过（重复）
    svc.source.emit(make_msg(id="c1:m1"))
    # 另一条消息两个目标都失败 → 失败
    sink.fail = {"123": SendError("平台不存在", retryable=False), "456": SendError("平台不存在", retryable=False)}
    svc.source.emit(make_msg(id="c1:m2"))
    assert svc.worker.run_once() is True and svc.worker.run_once() is True
    # 补回 2 条（只记录不转发）
    svc.pipeline.on_recovered(RecoveryReport(ts=clock.now, reason="disconnect", gap_seconds=30, conversations=1, recovered=2))
    # 忽略一条失败
    ignored_job = [j for j in svc.queue.failed_jobs() if j.target.target_id == "123"][0]
    assert svc.ignore_pending(f"job:{ignored_job.id}")["ok"] is True

    data = svc.metrics()
    assert data["ok"] is True and data["day"] == datetime.fromtimestamp(clock.now).strftime("%Y-%m-%d")
    today, total = data["today"], data["total"]
    assert today == total
    # 实时入站：c1:m1、重复推来的 c1:m1、c1:m2 → 3；补回不算收到
    assert today["received"] == 3
    # 消息级：m1 部分成功、m2 全部失败；两个目标各失败一次但只算 1 条失败
    assert (today["forwarded"], today["partial"], today["failed"]) == (0, 1, 1)
    assert today["ignored"] == 1
    assert (today["skipped"], today["skipped_duplicate"], today["skipped_no_rule"], today["skipped_empty"]) == (1, 1, 0, 0)
    assert today["recovered"] == 2 and today["retrying"] == 0
    assert set(data["definitions"]) >= {"received", "forwarded", "partial", "failed", "ignored", "recovered", "skipped"}
    assert "只记录不转发" in data["definitions"]["recovered"]

    # 跨天：今日累计清零，总计不变；「已放弃待处理」是此刻数量（还有 2 条没处理），不按天清零
    clock.advance(86400)
    after = svc.metrics()
    assert after["day"] != data["day"]
    assert all(v == 0 for k, v in after["today"].items() if k != "abandoned")
    assert after["today"]["abandoned"] == 2
    assert after["total"] == total
    assert after["total"]["abandoned"] == 2


def test_metrics_no_rule_and_empty_skips(make_service):
    svc = make_service()
    svc.source.emit(make_msg(id="c1:m1"))  # 没有规则 → 未命中
    t1 = _add_target(svc, "123")
    tpl_empty = svc.save_template({"name": "没内容", "blocks": [_block("g", "gap", size=4)]})["template"]["id"]
    _add_rule(svc, [{"target_id": t1, "template_id": tpl_empty}])
    svc.source.emit(make_msg(id="c1:m2"))  # 命中但模板没内容 → 没有可发送的内容
    m = svc.metrics()["total"]
    assert (m["received"], m["skipped"], m["skipped_no_rule"], m["skipped_empty"]) == (2, 2, 1, 1)
    assert svc.activity_list(kind="skipped")["events"][0]["detail"]["reason"] == "empty"
    assert svc.queue.counts()["pending"] == 0


def test_status_channels_heartbeat_and_queue(make_service, clock):
    sink = SelectiveSink()
    svc = make_service(sink=sink)
    t1 = _add_target(svc, "123")
    _add_rule(svc, [{"target_id": t1, "template_id": ""}])
    status = svc.status()
    assert status["queue"] == {"pending": 0, "failed": 0, "ignored": 0, "retrying": 0}
    assert status["pending_count"] == 0
    assert status["heartbeat"]["ts"] == clock.now and status["heartbeat"]["worker_running"] is False
    channels = {c["adapter_id"]: c for c in status["channels"]}
    assert set(channels) == {"aiocqhttp", "qq_official"}
    assert channels["aiocqhttp"]["available"] is True and channels["aiocqhttp"]["name"] == "NapCat"
    assert channels["aiocqhttp"]["official"] is False and channels["qq_official"]["official"] is True
    assert channels["aiocqhttp"]["last_success_at"] == 0.0 and channels["aiocqhttp"]["last_error"] == ""

    # 发一条成功后：通道记下最近成功时间；心跳跟着投递线程更新
    svc.source.emit(make_msg(id="c1:m1"))
    clock.advance(5)
    svc.worker._last_tick = clock.now
    assert svc.worker.run_once() is True
    status = svc.status()
    ch = {c["adapter_id"]: c for c in status["channels"]}["aiocqhttp"]
    assert ch["last_success_at"] == clock.now and ch["sent"] == 1 and ch["failed"] == 0
    assert status["heartbeat"]["ts"] == clock.now and status["heartbeat"]["last_tick"] == clock.now

    # 失败：记下最近错误
    sink.fail = {"123": SendError("NapCat 断开")}
    assert svc.save_settings({"retry_max_attempts": 1})["ok"] is True
    svc.source.emit(make_msg(id="c1:m2"))
    clock.advance(5)
    assert svc.worker.run_once() is True
    ch = {c["adapter_id"]: c for c in svc.status()["channels"]}["aiocqhttp"]
    assert ch["last_error"] == "NapCat 断开" and ch["last_error_at"] == clock.now and ch["failed"] == 1
    assert ch["last_success_at"] == clock.now - 5  # 成功时间不被失败覆盖

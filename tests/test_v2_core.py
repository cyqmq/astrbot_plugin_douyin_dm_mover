"""2.0 第 1 步验收：纯核心（路由、模板校验、渲染、策略）。"""

from __future__ import annotations

import time
from datetime import datetime

import pytest

from douyin_mover.core import defaults, policy, renderer, router, templates
from douyin_mover.core.model import (
    Button,
    IncomingMessage,
    Match,
    Media,
    Route,
    Source,
    SourceRef,
    TargetRef,
    Template,
)


# ============================================================
# 辅助
# ============================================================


def make_msg(
    *,
    id="c1:m1",
    kind="text",
    chat_kind="private",
    chat_id="u1",
    chat_name="阿明",
    sender_id="",
    sender_name="",
    text="你好",
    title="",
    link="",
    media=None,
    ts=None,
    recovered=False,
):
    return IncomingMessage(
        id=id,
        source=Source(kind=chat_kind, chat_id=chat_id, chat_name=chat_name, sender_id=sender_id, sender_name=sender_name),
        kind=kind,
        text=text,
        title=title,
        link=link,
        media=list(media or []),
        ts=ts if ts is not None else datetime(2027, 1, 1, 14, 32).timestamp(),
        recovered=recovered,
    )


def make_target(tid="123", adapter="aiocqhttp", kind="group", templates=None):
    return TargetRef(adapter_id=adapter, kind=kind, target_id=tid, templates=list(templates or []))


def make_route(rid="r1", name="规则", match=None, targets=None, enabled=True, fallback=False):
    return Route(
        id=rid,
        name=name,
        enabled=enabled,
        fallback=fallback,
        match=match or Match(),
        targets=targets if targets is not None else [make_target()],
    )


def blk(kind, label="", **kw):
    info = templates.KIND_INFO[kind]
    out = {"id": kw.pop("id", f"b_{kind}_{label or 'x'}"), "type": info["type"], "kind": kind, "x": 0, "y": kw.pop("y", 0)}
    if label or "label" in info["required"]:
        out["label"] = label
    out.update(kw)
    return out


# ============================================================
# 路由
# ============================================================


def test_router_empty_match_matches_everything():
    route = make_route()
    hits = router.resolve(make_msg(), [route])
    assert len(hits) == 1
    assert hits[0].route is route
    assert hits[0].target.target_id == "123"


def test_router_matches_source_and_type():
    route = make_route(
        match=Match(sources=[SourceRef(kind="private", id="u1")], types=["video_card"]),
    )
    assert router.resolve(make_msg(kind="video_card", chat_id="u1"), [route])
    assert router.resolve(make_msg(kind="text", chat_id="u1"), [route]) == []
    assert router.resolve(make_msg(kind="video_card", chat_id="u2"), [route]) == []


def test_router_group_source_matches_chat_id():
    route = make_route(match=Match(sources=[SourceRef(kind="group", id="g1")]))
    group_msg = make_msg(chat_kind="group", chat_id="g1", sender_id="u2", sender_name="小鹿")
    assert router.resolve(group_msg, [route])
    private_msg = make_msg(chat_kind="private", chat_id="g1")
    assert router.resolve(private_msg, [route]) == []


def test_router_empty_types_means_all():
    route = make_route(match=Match(types=[]))
    for kind in ("text", "image", "video_card", "emoji", "voice", "other"):
        assert router.resolve(make_msg(kind=kind), [route])


def test_router_skips_disabled_and_no_target():
    disabled = make_route(rid="r1", enabled=False)
    no_target = make_route(rid="r2", targets=[])
    assert router.resolve(make_msg(), [disabled, no_target]) == []


def test_router_fallback_only_when_no_normal_hit():
    normal = make_route(rid="r1", match=Match(types=["video_card"]))
    fallback = make_route(rid="r2", fallback=True, targets=[make_target("999")])
    # 普通规则命中 → 兜底不生效
    hits = router.resolve(make_msg(kind="video_card"), [normal, fallback])
    assert [h.target.target_id for h in hits] == ["123"]
    # 普通规则没命中 → 兜底生效
    hits = router.resolve(make_msg(kind="text"), [normal, fallback])
    assert [h.target.target_id for h in hits] == ["999"]
    assert hits[0].route.fallback is True


def test_router_fallback_still_checks_match():
    fallback = make_route(rid="r2", fallback=True, match=Match(types=["image"]))
    assert router.resolve(make_msg(kind="text"), [fallback]) == []
    assert len(router.resolve(make_msg(kind="image"), [fallback])) == 1


def test_router_multi_hit_order_and_targets():
    r1 = make_route(rid="r1", match=Match(types=["text"]), targets=[make_target("1"), make_target("2")])
    r2 = make_route(rid="r2", match=Match(types=["text", "image"]), targets=[make_target("3")])
    r3 = make_route(rid="r3", match=Match(types=["image"]), targets=[make_target("4")])
    hits = router.resolve(make_msg(kind="text"), [r1, r2, r3])
    assert [(h.route.id, h.target.target_id) for h in hits] == [("r1", "1"), ("r1", "2"), ("r2", "3")]


def test_router_private_match_uses_chat_id_not_sender():
    # 群聊里即使 sender_id 等于某个好友 uid，也不应命中只限私聊的规则
    route = make_route(match=Match(sources=[SourceRef(kind="private", id="u9")]))
    group_msg = make_msg(chat_kind="group", chat_id="g1", sender_id="u9", sender_name="阿明")
    assert router.resolve(group_msg, [route]) == []


# ============================================================
# 模板校验与归一化
# ============================================================


def test_derive_kind_legacy_and_defaults():
    assert templates.derive_kind({"type": "text", "label": "标题"}) == "title"
    assert templates.derive_kind({"type": "text", "label": "描述文字"}) == "desc"
    assert templates.derive_kind({"type": "button"}) == "button"
    assert templates.derive_kind({"type": "image"}) == "image"
    assert templates.derive_kind({"type": "divider"}) == "divider"
    assert templates.derive_kind({"type": "text", "kind": "heading"}) == "title"
    assert templates.derive_kind({"type": "text"}) == "text"
    assert templates.derive_kind({}) == "text"


def test_normalize_block_fills_defaults():
    b = templates.normalize_block({"type": "button", "kind": "button", "label": "打开"}, idx=2)
    assert b["style"] == "primary"
    assert b["url"] == ""
    assert b["id"].startswith("c_")
    assert b["x"] == 0
    assert b["y"] == 2 * templates.ROW_H

    g = templates.normalize_block({"type": "divider", "kind": "gap"})
    assert g["value"] == 16

    t = templates.normalize_block({"type": "text", "kind": "text", "label": "x", "y": 99, "width_cells": 3})
    assert t["y"] == 99
    assert "width_cells" not in t


def test_assign_order_keeps_same_row_groups():
    blocks = [
        {"kind": "text", "y": 0, "x": 0},
        {"kind": "desc", "y": 0, "x": 1},
        {"kind": "text", "y": 44, "x": 0},
        {"kind": "button", "y": 88, "x": 0},
        {"kind": "button", "y": 88, "x": 1},
        {"kind": "button", "y": 88, "x": 2},
        {"kind": "divider", "y": 132, "x": 0},
    ]
    out = templates.assign_order(blocks)
    assert [b["y"] for b in out] == [0, 0, 44, 88, 88, 88, 132]
    assert [b["x"] for b in out] == [0, 1, 0, 0, 1, 2, 0]


def test_normalize_blocks_sorts_by_y_then_x():
    blocks = [
        {"id": "b", "type": "text", "kind": "text", "label": "second", "y": 44, "x": 0},
        {"id": "c", "type": "text", "kind": "text", "label": "third", "y": 88, "x": 0},
        {"id": "a", "type": "text", "kind": "text", "label": "first", "y": 0, "x": 0},
    ]
    out = templates.normalize_blocks(blocks)
    assert [b["label"] for b in out] == ["first", "second", "third"]
    assert [b["y"] for b in out] == [0, 44, 88]


def test_row_info():
    blocks = [
        blk("button", "A", y=0),
        blk("button", "B", y=0),
        blk("button", "C", y=0),
        blk("text", "x", y=44),
    ]
    assert templates.row_info(blocks, 0) == {"pos": 0, "total": 3}
    assert templates.row_info(blocks, 2) == {"pos": 2, "total": 3}
    assert templates.row_info(blocks, 3) == {"pos": 0, "total": 1}


def test_validate_block_errors():
    assert templates.validate_block(blk("text", "ok")) == ""
    assert templates.validate_block(blk("text", "")) == "文本缺少内容"
    assert templates.validate_block(blk("link", "")) == "链接按钮缺少内容"
    assert templates.validate_block(blk("image_url", "", url="")) == "自定义图片缺少地址"
    assert templates.validate_block(blk("gif", "", url="https://x")) == ""
    assert templates.validate_block({"type": "text", "kind": "nope"}) == "非法积木类型: nope"
    assert templates.validate_block({"type": "image", "kind": "text", "label": "x"}) == "积木 kind「text」的 type 必须为「text」"
    assert templates.validate_block({"type": "button", "kind": "button", "label": "x", "style": "pink"}) == "按钮颜色非法: pink"


def test_validate_order_video_rules():
    ok = [blk("video", "", id="v1"), blk("text", "hi", y=44)]
    assert templates.validate_order(ok) == []
    ok_last = [blk("text", "hi"), blk("video", "", y=44, id="v2")]
    assert templates.validate_order(ok_last) == []

    two = [blk("video", "", id="v1"), blk("video", "", y=44, id="v2")]
    issues = templates.validate_order(two)
    assert "视频积木最多 1 个" in issues

    middle = [blk("text", "a"), blk("video", "", y=44, id="v3"), blk("text", "b", y=88)]
    issues = templates.validate_order(middle)
    assert "视频积木只能在第一位或最后一位" in issues


def test_validate_order_button_rules():
    six = [blk("button", str(i), y=0) for i in range(6)]
    issues = templates.validate_order(six)
    assert "按钮最多 5 个" in issues
    assert "按钮每行最多 5 个" in issues
    # 5 + 1 两行：总数超了，但每行没超
    two_rows = [blk("button", str(i), y=0 if i < 5 else 44) for i in range(6)]
    issues = templates.validate_order(two_rows)
    assert "按钮最多 5 个" in issues
    assert "按钮每行最多 5 个" not in issues

    early = [blk("button", "A"), blk("text", "x", y=44)]
    assert "按钮必须位于所有其他积木之后" in templates.validate_order(early)

    same_row_ok = [blk("text", "x", y=0), blk("button", "A", y=44), blk("button", "B", y=44), blk("button", "C", y=44)]
    assert templates.validate_order(same_row_ok) == []


def test_validate_order_reports_block_errors_and_missing_id():
    blocks = [{"type": "text", "kind": "text", "label": ""}]
    issues = templates.validate_order(blocks)
    assert any("第 1 块：文本缺少内容" in i for i in issues)
    assert any("第 1 块：缺少 id" in i for i in issues)


def test_validate_template():
    assert templates.validate_template(None) == ["未选择模板"]
    tpl = {"id": "t1", "name": "", "mode": "weird", "blocks": []}
    issues = templates.validate_template(tpl)
    assert "模板名称不能为空" in issues
    assert "模板类型必须为 auto/markdown/media" in issues
    good = {"id": "t1", "name": "默认", "mode": "auto", "blocks": [blk("text", "hi")]}
    assert templates.validate_template(good) == []
    # 默认模板必须合法
    assert templates.validate_template(defaults.default_template()) == []


def test_validate_templates_duplicate_ids():
    t1 = {"id": "a", "name": "一", "mode": "auto", "blocks": []}
    t2 = {"id": "a", "name": "二", "mode": "auto", "blocks": []}
    issues = templates.validate_templates([t1, t2])
    assert any("模板 id 重复" in i for i in issues)


def test_normalize_templates():
    out = templates.normalize_templates([{"name": "新模板", "mode": "bad", "blocks": []}])
    assert out[0]["name"] == "新模板"
    assert out[0]["mode"] == "auto"
    assert out[0]["id"].startswith("tpl_")


# ============================================================
# 渲染
# ============================================================


def test_render_default_template_plain():
    tpl = defaults.default_template()
    msg = make_msg(text="你好", link="https://www.douyin.com/video/1")
    out = renderer.render_template(tpl, msg, markdown=False)
    assert len(out) == 1
    r = out[0]
    assert r.mode == "plain"
    assert r.text == "[抖音] 阿明 · 14:32\n\n你好\n\n打开链接：https://www.douyin.com/video/1"
    assert r.buttons == []
    assert r.media == []


def test_render_default_template_markdown_uses_buttons():
    tpl = defaults.default_template()
    msg = make_msg(text="你好", link="https://www.douyin.com/video/1")
    out = renderer.render_template(tpl, msg, markdown=True)
    r = out[0]
    assert r.mode == "markdown"
    assert r.text == "[抖音] 阿明 · 14:32\n\n你好"
    assert r.buttons == [Button(label="打开链接", url="https://www.douyin.com/video/1", style="primary")]


def test_render_skips_link_button_when_no_link():
    tpl = defaults.default_template()
    out = renderer.render_template(tpl, make_msg(text="没有链接"), markdown=False)
    assert out[0].text == "[抖音] 阿明 · 14:32\n\n没有链接"
    assert out[0].buttons == []


def test_render_image_block_sends_all_images_and_skips_when_empty():
    tpl = Template(id="t", name="t", mode="auto", blocks=[blk("image", "", y=0)])
    imgs = [Media(type="image", url="https://x/1.png"), Media(type="image", url="https://x/2.png")]
    out = renderer.render_template(tpl, make_msg(media=imgs), markdown=False)
    assert [m.url for m in out[0].media] == ["https://x/1.png", "https://x/2.png"]
    assert out[0].text == ""
    assert renderer.render_template(tpl, make_msg(), markdown=False) == []


def test_render_custom_url_blocks_resolve_placeholders():
    tpl = Template(
        id="t",
        name="t",
        mode="auto",
        blocks=[
            blk("image_url", "", url="{image_url}", y=0),
            blk("video_url", "", url="{video_url}", y=44),
            blk("gif", "", url="https://x/a.gif", y=88),
        ],
    )
    msg = make_msg(media=[Media(type="image", url="https://x/p.jpg"), Media(type="video", url="https://x/v.mp4")])
    out = renderer.render_template(tpl, msg, markdown=False)
    assert [(m.type, m.url) for m in out[0].media] == [
        ("image", "https://x/p.jpg"),
        ("video", "https://x/v.mp4"),
        ("image", "https://x/a.gif"),
    ]


def test_render_same_row_text_merged_with_space():
    tpl = Template(
        id="t",
        name="t",
        mode="auto",
        blocks=[blk("text", "A", y=0), blk("desc", "B", y=0), blk("text", "C", y=44)],
    )
    out = renderer.render_template(tpl, make_msg(), markdown=False)
    assert out[0].text == "A B\n\nC"


def test_render_title_and_divider_markdown_and_plain():
    blocks = [blk("title", "标题", y=0), blk("divider", "", y=44), blk("gap", "", y=88, value=16)]
    tpl = Template(id="t", name="t", mode="markdown", blocks=blocks)
    out = renderer.render_template(tpl, make_msg(), markdown=False)
    assert out[0].mode == "markdown"
    assert out[0].text == "# 标题\n\n---"
    plain = Template(id="t2", name="t2", mode="auto", blocks=blocks)
    out = renderer.render_template(plain, make_msg(), markdown=False)
    assert out[0].text == "标题\n\n———"


def test_render_buttons_same_row_markdown():
    tpl = Template(
        id="t",
        name="t",
        mode="markdown",
        blocks=[blk("button", "A", url="https://a", y=0), blk("button", "B", url="https://b", y=0)],
    )
    out = renderer.render_template(tpl, make_msg(), markdown=False)
    assert [b.label for b in out[0].buttons] == ["A", "B"]
    assert out[0].text == ""


def test_render_media_mode_only_media():
    tpl = Template(id="t", name="t", mode="media", blocks=[blk("text", "会被忽略", y=0), blk("image", "", y=44)])
    msg = make_msg(media=[Media(type="image", url="https://x/1.png")])
    out = renderer.render_template(tpl, msg, markdown=True)
    assert out[0].mode == "media"
    assert out[0].text == ""
    assert [m.url for m in out[0].media] == ["https://x/1.png"]
    assert renderer.render_template(tpl, make_msg(), markdown=True) == []


def test_render_empty_template_returns_empty():
    tpl = Template(id="t", name="t", mode="auto", blocks=[])
    assert renderer.render_template(tpl, make_msg(), markdown=False) == []


def test_render_truncates_max_length():
    tpl = Template(id="t", name="t", mode="auto", blocks=[blk("text", "x" * 50, y=0)])
    out = renderer.render_template(tpl, make_msg(), markdown=False, max_length=10)
    assert len(out[0].text) == 10
    assert out[0].text.endswith("…")


def test_render_unknown_placeholder_kept_and_group_peer_name():
    tpl = Template(id="t", name="t", mode="auto", blocks=[blk("text", "{peer_name}/{unknown}", y=0)])
    group_msg = make_msg(chat_kind="group", chat_id="g1", chat_name="福利群", sender_id="u2", sender_name="小鹿")
    out = renderer.render_template(tpl, group_msg, markdown=False)
    assert out[0].text == "小鹿/{unknown}"


def test_render_context_desc_falls_back_to_title():
    ctx = renderer.build_context(make_msg(text="", title="卡片标题"))
    assert ctx["desc"] == "卡片标题"
    assert ctx["text"] == ""
    ctx2 = renderer.build_context(make_msg(text="正文", title="标题"))
    assert ctx2["desc"] == "正文"


def test_sample_message_renders_with_default_template():
    out = renderer.render_template(defaults.default_template(), defaults.sample_message(), markdown=False)
    assert len(out) == 1
    r = out[0]
    assert "阿明" in r.text
    assert "你好，这个视频链接还在吗？" in r.text
    assert [m.url for m in r.media] == [defaults.SAMPLE_IMAGE]
    assert "打开链接：" in r.text


# ============================================================
# 策略
# ============================================================


def test_retry_delay_and_should_retry():
    backoff = [5, 30, 120]
    assert policy.retry_delay(1, backoff) == 5
    assert policy.retry_delay(2, backoff) == 30
    assert policy.retry_delay(3, backoff) == 120
    assert policy.retry_delay(9, backoff) == 120
    assert policy.retry_delay(1, []) == 0.0
    assert policy.should_retry(1, 3) is True
    assert policy.should_retry(2, 3) is True
    assert policy.should_retry(3, 3) is False
    assert policy.should_retry(1, 1) is False


def test_dedupe_key_forwardable_and_target_key():
    msg = make_msg(id="chat1:msg9", recovered=False)
    assert policy.dedupe_key(msg) == "chat1:msg9"
    assert policy.is_forwardable(msg) is True
    assert policy.is_forwardable(make_msg(recovered=True)) is False
    assert policy.target_key(make_target("123")) == "aiocqhttp:group:123"


def test_token_bucket_unlimited_and_limit():
    unlimited = policy.TokenBucket(0)
    for _ in range(100):
        assert unlimited.wait_time(0) == 0.0
        unlimited.consume()

    bucket = policy.TokenBucket(60)  # 1 个/秒，容量 60
    assert bucket.wait_time(0) == 0.0
    bucket.consume()
    assert bucket.tokens == 59
    # 用光
    bucket.consume(59)
    assert bucket.tokens == 0
    wait = bucket.wait_time(0)
    assert wait == pytest.approx(1.0)
    # 过 0.5 秒仍不够
    assert bucket.wait_time(0.5) == pytest.approx(0.5)
    # 过 1 秒够了
    assert bucket.wait_time(1.0) == 0.0


def test_rate_limiter_global_and_per_target():
    limiter = policy.RateLimiter(global_per_min=120, per_target_per_min=60)  # 全局 2/秒，每目标 1/秒
    now = 1000.0
    # t1 用光自己的 60 个（全局还剩 60）
    assert all(limiter.try_take("t1", now) == 0.0 for _ in range(60))
    # 同一目标立即再发：目标桶空，需等 1 秒（全局不扣）
    assert limiter.try_take("t1", now) == pytest.approx(1.0)
    # 另一个目标可以立即发，也用光 60 个（全局用光）
    assert all(limiter.try_take("t2", now) == 0.0 for _ in range(60))
    # 全局也空了：新目标要等 0.5 秒
    assert limiter.try_take("t3", now) == pytest.approx(0.5)
    # 1 秒后目标 t1 恢复，全局也回填了 2 个
    assert limiter.try_take("t1", now + 1.0) == 0.0


def test_rate_limiter_unlimited():
    limiter = policy.RateLimiter(0, 0)
    for _ in range(1000):
        assert limiter.try_take("t1", 0.0) == 0.0
    assert time.time() > 0


# ============================================================
# 借鉴参考项目后补充的能力
# ============================================================


def test_router_hit_reason_explains_why():
    route = make_route(
        name="视频卡片 → 福利群",
        match=Match(sources=[SourceRef(kind="private", id="u1")], types=["video_card"]),
    )
    msg = make_msg(kind="video_card", chat_id="u1")
    hits = router.resolve(msg, [route])
    assert hits[0].matched == ("来源", "类型")
    assert hits[0].used_fallback is False
    assert hits[0].reason == "规则「视频卡片 → 福利群」命中（按来源、类型）"


def test_router_reason_for_catch_all_and_fallback_and_none():
    catch_all = make_route(name="全部")
    assert router.resolve(make_msg(), [catch_all])[0].reason == "规则「全部」命中（按全部消息）"

    fallback = make_route(rid="r2", name="兜底群", fallback=True)
    hits = router.resolve(make_msg(), [fallback])
    assert hits[0].used_fallback is True
    assert hits[0].reason == "兜底规则「兜底群」命中（按全部消息）"
    assert router.explain(make_msg(), [fallback]) == "兜底规则「兜底群」命中（按全部消息）"
    assert router.explain(make_msg(), []) == "没有规则命中这条消息"


def test_router_explain_lists_each_route_once():
    r1 = make_route(rid="r1", name="甲", targets=[make_target("1"), make_target("2")])
    r2 = make_route(rid="r2", name="乙", match=Match(types=["text"]), targets=[make_target("3")])
    text = router.explain(make_msg(), [r1, r2])
    assert text.count("「甲」") == 1
    assert "「乙」" in text


def test_router_dedupes_same_target_written_twice_in_one_route():
    route = make_route(targets=[make_target("1"), make_target("1"), make_target("2")])
    hits = router.resolve(make_msg(), [route])
    assert [h.target.target_id for h in hits] == ["1", "2"]


def test_router_matched_conditions_none_when_not_matching():
    route = make_route(match=Match(types=["image"]))
    assert router.matched_conditions(route, make_msg(kind="text")) is None
    assert router.matched_conditions(route, make_msg(kind="image")) == ["类型"]
    assert router.source_label("group") == "群聊"


def test_placeholders_are_single_pass_no_injection():
    # 正文里写了 {link}，不能被替换成真实链接
    msg = make_msg(text="看这个 {link} 和 {peer_name}", link="https://www.douyin.com/video/1")
    out = renderer.render_template(defaults.default_template(), msg, markdown=False)
    assert "看这个 {link} 和 {peer_name}" in out[0].text
    assert "https://www.douyin.com/video/1" in out[0].text  # 只出现在按钮降级那一行
    assert out[0].text.count("https://www.douyin.com/video/1") == 1


def test_unknown_placeholders_listed_in_order():
    from douyin_mover.core.placeholders import unknown_placeholders

    assert unknown_placeholders("{peer_name} {foo} {bar} {foo}") == ["foo", "bar"]
    assert unknown_placeholders("没有占位符") == []
    assert renderer.PLACEHOLDER_LABELS["peer_name"]


def test_normalize_blocks_dedupes_block_ids_and_is_idempotent():
    blocks = [
        {"id": "dup", "type": "text", "kind": "text", "label": "A", "y": 0, "x": 0},
        {"id": "dup", "type": "text", "kind": "text", "label": "B", "y": 44, "x": 0},
        {"type": "button", "kind": "button", "label": "打开", "y": 88, "x": 0},
    ]
    once = templates.normalize_blocks(blocks)
    ids = [b["id"] for b in once]
    assert len(ids) == len(set(ids))
    twice = templates.normalize_blocks(once)
    assert twice == once


def test_template_warnings():
    assert templates.template_warnings(defaults.default_template()) == []
    tpl = {
        "id": "t",
        "name": "t",
        "mode": "auto",
        "blocks": [
            {"id": "a", "type": "text", "kind": "text", "label": "{peer_nam} {nope}", "x": 0, "y": 0},
            {"id": "a", "type": "button", "kind": "button", "label": "打开", "url": "{link}", "x": 0, "y": 44},
        ],
    }
    notes = templates.template_warnings(tpl)
    assert any("积木编号重复" in n for n in notes)
    assert any("{peer_nam}" in n and "{nope}" in n for n in notes)
    assert not any("{link}" in n for n in notes)
    assert templates.template_warnings(None) == []


def test_delivery_key_and_retryable_flag():
    msg = make_msg(id="c1:m1")
    target = make_target("123")
    assert policy.delivery_key(msg, target) == "c1:m1->aiocqhttp:group:123"
    assert policy.should_retry(1, 3) is True
    assert policy.should_retry(1, 3, retryable=False) is False

    from douyin_mover.delivery.ports import SendError

    assert SendError("x").retryable is True
    assert SendError("x", retryable=False).retryable is False


def test_token_bucket_reconfigure_clamps_tokens():
    bucket = policy.TokenBucket(60)
    bucket.consume(50)  # 剩 10
    bucket.reconfigure(5, 0.0)
    assert bucket.per_minute == 5
    assert bucket.capacity == 5.0
    assert bucket.tokens == 5.0


def test_rate_limiter_reconfigure_hot_apply():
    limiter = policy.RateLimiter(global_per_min=0, per_target_per_min=0)
    now = 500.0
    assert all(limiter.try_take("t1", now) == 0.0 for _ in range(100))
    # 热改：每目标 1 条/分钟，全局 2 条/分钟
    limiter.reconfigure(2, 1, now)
    assert limiter.try_take("t1", now) == pytest.approx(60.0)
    assert limiter.try_take("t2", now) == pytest.approx(30.0)
    # 目标被删除后释放桶
    limiter.forget_target("t1")
    assert "t1" not in limiter.buckets


# ============================================================
# 规则与设置校验
# ============================================================


def test_validate_routes_ok():
    from douyin_mover.core import validate

    routes = [
        make_route(rid="r1", name="甲", match=Match(sources=[SourceRef(kind="private", id="u1")], types=["text"]),
                   targets=[make_target("1", templates=["t1"])]),
        make_route(rid="r2", name="兜底", fallback=True, match=Match(), targets=[make_target("2")]),
    ]
    assert validate.validate_routes(routes, template_ids={"t1"}, platform_ids={"aiocqhttp"}) == []


def test_validate_routes_reports_problems():
    from douyin_mover.core import validate

    bad = [
        {"name": "", "match": {"sources": [{"kind": "nope", "id": ""}], "types": ["bogus"]}, "targets": []},
        {"id": "r1", "name": "甲", "targets": [{"adapter_id": "ghost", "kind": "channel", "target_id": "", "templates": ["missing"]}]},
        {"id": "r1", "name": "乙", "targets": [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "1"}]},
        {"id": "r3", "name": "丙", "targets": "不是列表"},
    ]
    issues = validate.validate_routes(bad, template_ids={"t1"}, platform_ids={"aiocqhttp"})
    joined = "\n".join(issues)
    assert "第 1 条规则缺少 id" in joined
    assert "第 1 条规则缺少名称" in joined
    assert "规则「第 1 条」的来源格式不正确" in joined
    assert "规则「第 1 条」的消息类型不正确：bogus" in joined
    assert "规则「第 1 条」没有目标" in joined
    assert "目标平台「ghost」不存在" in joined
    assert "目标类型不正确" in joined
    assert "目标缺少会话编号" in joined
    assert "引用了不存在的模板：missing" in joined
    assert "规则 id 重复：r1" in joined
    assert "规则「丙」的目标列表格式不正确" in joined
    assert "规则「丙」没有目标" in joined
    assert validate.validate_routes("nope") == ["规则列表格式不正确"]


def test_validate_settings():
    from douyin_mover.core import validate

    assert validate.validate_settings(defaults.default_settings(), template_ids={"default"}) == []
    # 只传要改的键也能校验
    assert validate.validate_settings({"log_level": "WARNING"}) == []
    issues = validate.validate_settings(
        {
            "unknown_key": 1,
            "rate_limit_global_per_min": -1,
            "retry_max_attempts": 0,
            "retry_backoff_seconds": [],
            "recovery_enabled": "yes",
            "recovery_conversations": 999,
            "max_message_length": True,
            "max_media_per_batch": 31,
            "log_level": "TRACE",
            "alert_target": 123,
            "default_template_id": "missing",
        },
        template_ids={"default"},
    )
    joined = "\n".join(issues)
    assert "未知设置项：unknown_key" in joined
    assert "全局每分钟条数必须在 0–6000 之间" in joined
    assert "重试次数必须在 1–10 之间" in joined
    assert "重试间隔必须是非空列表" in joined
    assert "断线补拉开关必须是开或关" in joined
    assert "补拉检查的会话数必须在 1–500 之间" in joined
    assert "单条最大字数必须是整数" in joined
    assert "每批最多媒体数必须在 1–30 之间" in joined
    assert "日志级别必须是" in joined
    assert "告警会话必须是文本" in joined
    assert "默认模板不存在：missing" in joined
    assert validate.validate_settings([], None) == ["设置格式不正确"]

"""2.0 第 1 步验收：纯核心（路由、内置排版、策略、规则/设置校验）。"""

from __future__ import annotations

import time
from datetime import datetime

import pytest

from douyin_mover.core import defaults, format as fmt, policy, router
from douyin_mover.core.model import (
    IncomingMessage,
    Match,
    Media,
    Route,
    Source,
    SourceRef,
    TargetRef,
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


def make_target(tid="123", adapter="aiocqhttp", kind="group"):
    return TargetRef(adapter_id=adapter, kind=kind, target_id=tid)


def make_route(rid="r1", name="规则", match=None, targets=None, enabled=True, fallback=False):
    return Route(
        id=rid,
        name=name,
        enabled=enabled,
        fallback=fallback,
        match=match or Match(),
        targets=targets if targets is not None else [make_target()],
    )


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


# ============================================================
# 内置排版（固定格式；2.0 暂不提供自定义模板）
# ============================================================


def test_format_private_text():
    out = fmt.format_message(make_msg(text="你好"))
    assert out is not None
    assert out.text == "[抖音] 阿明 · 14:32\n你好"
    assert out.media == []


def test_format_group_text_shows_group_and_sender():
    msg = make_msg(chat_kind="group", chat_id="g1", chat_name="福利群", sender_id="u2", sender_name="小红", text="群里好")
    out = fmt.format_message(msg)
    assert out is not None
    assert out.text == "[抖音群] 福利群 · 小红 · 14:32\n群里好"


def test_format_unknown_names_never_fall_back_to_ids():
    private = make_msg(chat_id="2001", chat_name="", text="hi")
    out = fmt.format_message(private)
    assert out is not None
    assert out.text.splitlines()[0] == "[抖音] 未知用户 · 14:32"
    assert "2001" not in out.text

    group = make_msg(chat_kind="group", chat_id="9001", chat_name="", sender_id="4001", sender_name="", text="hi")
    out = fmt.format_message(group)
    assert out is not None
    assert out.text.splitlines()[0] == "[抖音群] 未知群聊 · 未知用户 · 14:32"
    assert "9001" not in out.text and "4001" not in out.text


def test_format_video_card_title_body_link():
    msg = make_msg(
        kind="video_card",
        title="好看的海",
        text="视频简介",
        link="https://www.douyin.com/video/7399",
        media=[Media(type="image", url="https://c/cover.jpg"), Media(type="video", url="https://v/play.mp4", cover="https://c/cover.jpg")],
    )
    out = fmt.format_message(msg)
    assert out is not None
    assert out.text == "[抖音] 阿明 · 14:32\n好看的海\n视频简介\nhttps://www.douyin.com/video/7399"
    assert [m.type for m in out.media] == ["image", "video"]
    assert [m.url for m in out.media] == ["https://c/cover.jpg", "https://v/play.mp4"]


def test_format_does_not_repeat_title_when_text_equals_title():
    out = fmt.format_message(make_msg(kind="video_card", title="同一个标题", text="同一个标题"))
    assert out is not None
    assert out.text == "[抖音] 阿明 · 14:32\n同一个标题"


def test_format_media_dedupe_and_voice_as_text():
    msg = make_msg(
        kind="other",
        text="",
        media=[
            Media(type="image", url="https://i/1.jpg"),
            Media(type="image", url="https://i/1.jpg"),
            Media(type="emoji", url="https://e/1.gif"),
            Media(type="video", url="https://v/1.mp4"),
            Media(type="voice", url="https://a/1.mp3"),
            Media(type="image", url=""),
        ],
    )
    out = fmt.format_message(msg)
    assert out is not None
    assert out.text == "[抖音] 阿明 · 14:32\n语音：https://a/1.mp3"
    assert [m.url for m in out.media] == ["https://i/1.jpg", "https://e/1.gif", "https://v/1.mp4"]


def test_format_returns_none_when_nothing_to_send():
    assert fmt.format_message(make_msg(kind="image", text="", title="", link="", media=[])) is None
    assert fmt.format_message(make_msg(kind="other", text="   ", title="", link="", media=[Media(type="image", url="")])) is None


def test_format_keeps_long_text_untruncated():
    # 长文字不截断（不丢内容）：发送端按「每条消息最多字数」和换行拆成多条 QQ 消息
    out = fmt.format_message(make_msg(text="x" * 100), max_length=20)
    assert out is not None
    assert out.text.endswith("x" * 100)
    assert len(out.text) > 100


def test_format_keeps_braces_in_body_and_handles_bad_timestamp():
    out = fmt.format_message(make_msg(text="看这个 {link} 和 {peer_name}", link="https://www.douyin.com/video/1"))
    assert out is not None
    assert "看这个 {link} 和 {peer_name}" in out.text
    assert out.text.count("https://www.douyin.com/video/1") == 1

    weird = make_msg(text="x", ts=1e30)
    out = fmt.format_message(weird)
    assert out is not None and out.text.endswith("\nx")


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
                   targets=[make_target("1")]),
        make_route(rid="r2", name="兜底", fallback=True, match=Match(), targets=[make_target("2")]),
    ]
    assert validate.validate_routes(routes, platform_ids={"aiocqhttp"}) == []
    assert validate.validate_routes([r.to_dict() for r in routes]) == []


def test_validate_routes_reports_problems():
    from douyin_mover.core import validate

    bad = [
        {"name": "", "match": {"sources": [{"kind": "nope", "id": ""}], "types": ["bogus"]}, "targets": []},
        {"id": "r1", "name": "甲", "targets": [{"adapter_id": "ghost", "kind": "channel", "target_id": ""}]},
        {"id": "r1", "name": "乙", "targets": [{"adapter_id": "aiocqhttp", "kind": "group", "target_id": "1"}]},
        {"id": "r3", "name": "丙", "targets": "不是列表"},
        {"id": "r4", "name": "丁", "targets": ["not-a-dict"]},
    ]
    issues = validate.validate_routes(bad, platform_ids={"aiocqhttp"})
    joined = "\n".join(issues)
    assert "第 1 条规则缺少 id" in joined
    assert "第 1 条规则缺少名称" in joined
    assert "规则「第 1 条」的来源格式不正确" in joined
    assert "规则「第 1 条」的消息类型不正确：bogus" in joined
    assert "规则「第 1 条」没有目标" in joined
    assert "目标平台「ghost」不存在" in joined
    assert "目标类型不正确" in joined
    assert "目标缺少会话编号" in joined
    assert "规则「丁」的目标格式不正确" in joined
    assert "规则 id 重复：r1" in joined
    assert "规则「丙」的目标列表格式不正确" in joined
    assert "规则「丙」没有目标" in joined
    assert validate.validate_routes("nope") == ["规则列表格式不正确"]


def test_validate_settings():
    from douyin_mover.core import validate

    assert validate.validate_settings(defaults.default_settings()) == []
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
        }
    )
    joined = "\n".join(issues)
    assert "未知设置项：unknown_key" in joined
    assert "全局每分钟条数必须在 0–6000 之间" in joined
    assert "最多尝试次数（含首次）必须在 1–10 之间" in joined
    assert "重试间隔必须是非空列表" in joined
    assert "断线补拉开关必须是开或关" in joined
    assert "补拉检查的会话数必须在 1–500 之间" in joined
    assert "每条 QQ 消息最多字数必须是整数" in joined
    assert "每批最多媒体数必须在 1–30 之间" in joined
    assert "日志级别必须是" in joined
    assert "告警会话必须是文本" in joined
    assert validate.validate_settings([]) == ["设置格式不正确"]
    assert validate.validate_settings({"retry_backoff_seconds": [1, "x"]}) == ["重试间隔必须是 0–86400 秒之间的数字"]
    # 重试间隔个数必须 = 最多尝试次数（含首次）- 1
    mismatch = validate.validate_settings({"retry_max_attempts": 4, "retry_backoff_seconds": [5, 30]})
    assert mismatch == ["重试间隔的个数要和尝试次数对应：最多尝试 4 次（含首次）需要 3 个间隔，现在有 2 个"]
    assert validate.validate_settings({"retry_max_attempts": 1, "retry_backoff_seconds": []}) == []
    assert validate.validate_settings({"retry_max_attempts": 1, "retry_backoff_seconds": [5]}) == [
        "最多尝试 1 次（含首次）表示不自动重试，重试间隔请留空"
    ]
    assert validate.validate_settings({"max_message_length": 3501}) == ["每条 QQ 消息最多字数必须在 1–3500 之间"]

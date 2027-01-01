"""MessageBuilder 测试：模板链、默认链、占位符渲染与积木校验。"""
from __future__ import annotations

from tests.helpers import (
    ActionRow,
    Button,
    Image,
    MessageChain,
    MessageType,
    Plain,
    Video,
    make_msg,
)

from dyf_core.message_builder import MessageBuilder
from dyf_core.model import validate_block


def _builder(**overrides):
    overrides.setdefault("header_template", "[转发] {source} {peer_name}")
    overrides.setdefault("markdown_enabled", False)
    overrides.setdefault("sanitize_body", True)
    return MessageBuilder(**overrides)


# ---------------------------------------------------------------------------
# build_template_chains
# ---------------------------------------------------------------------------
def test_build_template_chains_plain_renders_placeholders():
    builder = _builder()
    msg = make_msg(card={"title": "T"}, text="body")
    tpl = {
        "blocks": [{"type": "text", "data": {"text": "标题:{title}"}}],
        "msg_type": "plain",
    }
    chains = builder.build_template_chains(tpl, msg)
    assert len(chains) == 1
    comps = chains[0].chain
    assert len(comps) == 1
    assert isinstance(comps[0], Plain)
    assert comps[0].text == "标题:T"


def test_build_template_chains_markdown_button_action_row():
    builder = _builder(markdown_enabled=True)
    msg = make_msg(card={"title": "T"})
    tpl = {
        "blocks": [
            {"type": "text", "data": {"text": "看视频"}},
            {
                "type": "text",
                "data": {"text": "[[button:label|https://example.com/v|success]]"},
            },
        ],
        "msg_type": "markdown",
    }
    chains = builder.build_template_chains(tpl, msg)
    assert len(chains) == 1
    comps = chains[0].chain
    assert isinstance(comps[0], Plain)
    assert comps[0].text == "看视频"
    row = comps[1]
    assert isinstance(row, ActionRow)
    assert len(row.buttons) == 1
    btn = row.buttons[0]
    assert isinstance(btn, Button)
    assert btn.label == "label"
    assert btn.style == Button.Style.SUCCESS
    assert btn.action.url == "https://example.com/v"


def test_build_template_chains_video_splits_into_two_chains():
    builder = _builder(markdown_enabled=True)
    msg = make_msg(card={"title": "T"}, video_url="https://v/x.mp4")
    tpl = {
        "blocks": [
            {"type": "text", "data": {"text": "标题:{title}"}},
            {"type": "video", "data": {}},
        ],
        "msg_type": "markdown",
    }
    chains = builder.build_template_chains(tpl, msg)
    assert len(chains) == 2
    plain_texts = [
        c.text
        for chain in chains
        for c in chain.chain
        if isinstance(c, Plain)
    ]
    assert any("标题:T" in t for t in plain_texts)
    video_files = [
        c.file
        for chain in chains
        for c in chain.chain
        if isinstance(c, Video)
    ]
    assert video_files == ["https://v/x.mp4"]


def test_build_template_chains_media_image_block_uses_image_url():
    builder = _builder()
    msg = make_msg(media_urls=["https://img/main.jpg"])
    tpl = {"blocks": [{"type": "image", "data": {}}], "msg_type": "media"}
    chains = builder.build_template_chains(tpl, msg)
    assert len(chains) == 1
    comps = chains[0].chain
    assert len(comps) == 1
    assert isinstance(comps[0], Image)
    assert comps[0].file == "https://img/main.jpg"


def test_build_template_chains_media_flat_image_url_block():
    builder = _builder()
    msg = make_msg()
    tpl = {
        "blocks": [
            {
                "type": "image",
                "kind": "image_url",
                "url": "https://img/custom.jpg",
                "label": "图",
            }
        ],
        "msg_type": "media",
    }
    chains = builder.build_template_chains(tpl, msg)
    assert len(chains) == 1
    comps = chains[0].chain
    assert len(comps) == 1
    assert isinstance(comps[0], Image)
    assert comps[0].file == "https://img/custom.jpg"


def test_build_template_chains_empty_returns_empty_list():
    builder = _builder()
    msg = make_msg()
    assert builder.build_template_chains({}, msg) == []
    assert builder.build_template_chains({"blocks": []}, msg) == []
    blank = {
        "blocks": [{"type": "text", "data": {"text": "   "}}],
        "msg_type": "plain",
    }
    assert builder.build_template_chains(blank, msg) == []


# ---------------------------------------------------------------------------
# build_chain
# ---------------------------------------------------------------------------
def test_build_chain_text_message_two_plain():
    builder = _builder()
    msg = make_msg(text="hello world")
    result = builder.build_chain(msg)
    assert isinstance(result, MessageChain)
    comps = result.chain
    assert len(comps) == 2
    assert all(isinstance(c, Plain) for c in comps)
    assert comps[0].text == "[转发] 抖音 测试用户"
    assert comps[1].text == "\nhello world"


def test_build_chain_with_text_false_only_media():
    builder = _builder()
    msg = make_msg(
        type=MessageType.IMAGE,
        text="should not appear",
        media_urls=["https://img/1.jpg", "https://img/2.jpg"],
    )
    result = builder.build_chain(msg, with_text=False)
    assert isinstance(result, MessageChain)
    comps = result.chain
    assert all(isinstance(c, Image) for c in comps)
    assert [c.file for c in comps] == ["https://img/1.jpg", "https://img/2.jpg"]


def test_build_chain_truncates_body_with_ellipsis():
    builder = _builder(max_length=10, sanitize_body=False)
    msg = make_msg(text="abcdefghijklmnopqrstuvwxyz")
    comps = builder.build_chain(msg).chain
    assert comps[1].text == "\nabcdefg..."


def test_build_chain_sanitizes_body_markdown_chars():
    builder = _builder()
    msg = make_msg(text="**粗体** `code` ~~del~~ *star*")
    comps = builder.build_chain(msg).chain
    assert comps[1].text == "\n粗体 code del star"


def test_build_chain_media_param_subset():
    builder = _builder()
    msg = make_msg(
        type=MessageType.IMAGE,
        text="",
        media_urls=[
            "https://img/1.jpg",
            "https://img/2.jpg",
            "https://img/3.jpg",
        ],
    )
    result = builder.build_chain(msg, media=["https://img/2.jpg"])
    images = [c.file for c in result.chain if isinstance(c, Image)]
    assert images == ["https://img/2.jpg"]


def test_build_chain_image_message_uses_image_from_url():
    builder = _builder()
    msg = make_msg(type=MessageType.IMAGE, text="", media_urls=["https://img/photo.jpg"])
    result = builder.build_chain(msg)
    images = [c for c in result.chain if isinstance(c, Image)]
    assert len(images) == 1
    assert images[0].file == "https://img/photo.jpg"


def test_build_chain_video_card_include_link_in_body():
    msg = make_msg(
        type=MessageType.VIDEO_CARD,
        text="视频描述",
        card={"itemId": "123456"},
        media_urls=[],
    )
    builder = _builder(markdown_enabled=False, include_link=True)
    result = builder.build_chain(msg)
    assert isinstance(result, MessageChain)
    texts = [c.text for c in result.chain if isinstance(c, Plain)]
    assert any("https://www.douyin.com/video/123456" in t for t in texts)

    builder_no_link = _builder(markdown_enabled=False, include_link=False)
    result2 = builder_no_link.build_chain(msg)
    texts2 = [c.text for c in result2.chain if isinstance(c, Plain)]
    assert all("https://www.douyin.com/video/123456" not in t for t in texts2)


def test_build_chain_template_branch_when_markdown_disabled():
    builder = _builder(
        markdown_enabled=False,
        templates=[
            {
                "msg_type": "auto",
                "blocks": [{"type": "text", "data": {"text": "**{peer_name}**"}}],
            }
        ],
    )
    msg = make_msg(text="body")
    result = builder.build_chain(msg)
    # 用户模板（auto）在 markdown 关闭时走纯文本分支并净化 markdown 字符
    assert isinstance(result, list)
    assert len(result) == 1
    comps = result[0].chain
    assert len(comps) == 1
    assert isinstance(comps[0], Plain)
    assert comps[0].text == "测试用户"


def test_build_chain_markdown_template_forces_markdown_when_disabled():
    builder = _builder(
        markdown_enabled=False,
        templates=[
            {
                "msg_type": "markdown",
                "blocks": [{"type": "text", "data": {"text": "**{peer_name}**"}}],
            }
        ],
    )
    result = builder.build_chain(make_msg(text="body"))
    comps = result[0].chain
    assert isinstance(comps[0], Plain)
    assert comps[0].text == "**测试用户**"


# ---------------------------------------------------------------------------
# render_blocks / validate_block
# ---------------------------------------------------------------------------
def test_render_blocks_replaces_placeholders():
    builder = _builder()
    ctx = {
        "source": "抖音",
        "peer_name": "小明",
        "time": "12:00",
        "title": "标题",
        "desc": "描述",
        "link": "https://www.douyin.com/video/9",
        "image_url": "https://img/1.jpg",
        "video_url": "https://v/1.mp4",
    }
    blocks = [
        {"type": "text", "data": {"text": "{title} - {peer_name}"}},
        {"type": "title"},
        {"type": "desc"},
    ]
    out = builder.render_blocks(blocks, ctx, markdown=True)
    assert out == "标题 - 小明\n\n标题\n\n描述"


def test_render_blocks_merges_same_row_inline_text():
    """同一 y 的连续文本/描述积木合并为一行（空格分隔），不同 y 仍分行。"""
    builder = _builder()
    ctx = {
        "source": "抖音", "peer_name": "小明", "time": "12:00",
        "title": "标题", "desc": "描述", "link": "https://www.douyin.com/video/9",
        "image_url": "https://img/1.jpg", "video_url": "https://v/1.mp4",
    }
    blocks = [
        {"type": "text", "kind": "text", "label": "{source}", "x": 0, "y": 0},
        {"type": "text", "kind": "text", "label": "{time}", "x": 1, "y": 0},
        {"type": "text", "kind": "desc", "label": "{peer_name}", "x": 2, "y": 0},
        {"type": "text", "kind": "text", "label": "{title}", "x": 0, "y": 44},
    ]
    out = builder.render_blocks(blocks, ctx, markdown=True)
    assert out == "抖音 12:00 小明\n\n标题"


def test_render_blocks_same_row_buttons_not_merged_into_text():
    """同 y 按钮不参与文本行合并（仍各自成标记，由 _button_groups 合并为 ActionRow）。"""
    builder = _builder()
    ctx = {"link": "https://www.douyin.com/video/9"}
    blocks = [
        {"type": "button", "kind": "button", "label": "A", "url": "{link}", "style": "primary", "x": 0, "y": 0},
        {"type": "button", "kind": "link", "label": "B", "url": "{link}", "style": "default", "x": 1, "y": 0},
    ]
    out = builder.render_blocks(blocks, ctx, markdown=True)
    assert "[[button:A|" in out and "[[button:B|" in out
    assert "\n\n" in out


def test_validate_block_valid_cases():
    assert validate_block({"type": "text", "data": {"text": "hello"}}) is None
    assert validate_block({"type": "text", "data": {"text": "标题:{title}"}}) is None
    assert validate_block({"type": "button", "data": {}}) is None
    assert validate_block({"type": "image", "data": {}}) is None
    assert validate_block({"type": "divider"}) is None
    assert (
        validate_block(
            {"type": "button", "kind": "button", "label": "打开", "style": "success"}
        )
        is None
    )
    assert (
        validate_block(
            {"type": "image", "kind": "image_url", "url": "https://img/1.jpg"}
        )
        is None
    )


def test_validate_block_invalid_cases():
    assert validate_block("not a dict") == "积木必须是对象"
    err = validate_block({"type": "text", "data": {}})
    assert err and "text" in err
    assert validate_block({"type": "text", "data": {"text": "   "}})
    err = validate_block({"type": "unknown", "data": {}})
    assert err and "非法积木类型" in err
    err = validate_block({"type": "text", "data": "not-dict"})
    assert err and "data" in err

    # 扁平卡校验：未知 kind / type 不一致 / 缺必填 / 非法 style
    assert validate_block({"type": "text", "kind": "nope", "label": "x"})
    assert validate_block({"type": "image", "kind": "text", "label": "x"})
    assert validate_block({"type": "button", "kind": "button"})
    err = validate_block(
        {"type": "button", "kind": "button", "label": "x", "style": "rainbow"}
    )
    assert err and "style" in err

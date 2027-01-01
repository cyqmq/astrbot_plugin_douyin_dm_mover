"""视频卡 / 图集分享的消息补全（标题、简介、正确跳转链接、封面与视频直链）。

网络请求走 media.fetch_aweme_detail（aweme/detail，带签名）；本模块的
apply_aweme_detail 是纯函数，便于离线测试。调用方应在后台线程里执行，
不要阻塞接收线程。
"""
from __future__ import annotations

from collections.abc import Callable

from ..core.model import IncomingMessage, Media
from ._log import logger
from .media import fetch_aweme_detail

ENRICH_KINDS = ("video_card", "image")


def item_id_of(msg: IncomingMessage) -> str:
    """从链接里取作品 id（/video/<id> 或 /note/<id>）。"""
    link = (msg.link or "").strip()
    for marker in ("/video/", "/note/", "/share/video/", "/share/note/"):
        if marker in link:
            tail = link.split(marker, 1)[1]
            item = tail.split("?", 1)[0].split("/", 1)[0]
            if item.isdigit():
                return item
    return ""


def apply_aweme_detail(msg: IncomingMessage, detail: dict | None) -> IncomingMessage:
    """把作品详情合并进消息（原地修改并返回 msg）。detail 为空/报错时原样返回。"""
    if not isinstance(detail, dict) or detail.get("error"):
        return msg
    item_id = item_id_of(msg)
    images = [str(u) for u in (detail.get("images") or []) if u]
    is_album = bool(images)
    desc = str(detail.get("desc") or "").strip()
    cover = str(detail.get("cover") or "").strip()
    play_url = str(detail.get("play_url") or "").strip()

    if desc and not msg.title:
        msg.title = desc
    if desc and desc not in msg.text:
        msg.text = f"{msg.text}\n{desc}".strip() if msg.text else desc

    if item_id:
        msg.link = (
            f"https://www.douyin.com/note/{item_id}"
            if is_album
            else f"https://www.douyin.com/video/{item_id}"
        )

    existing = {m.url for m in msg.media if m.url}
    if cover and cover not in existing:
        msg.media.append(Media(type="image", url=cover))
        existing.add(cover)
    for img in images:
        if img not in existing:
            msg.media.append(Media(type="image", url=img))
            existing.add(img)
    if not is_album and play_url and play_url not in existing:
        msg.media.append(Media(type="video", url=play_url, cover=cover))
    return msg


class VideoEnricher:
    """按需补全作品详情：http_provider 返回当前会话的 DouyinHttpPy（没有就跳过）。"""

    def __init__(self, http_provider: Callable[[], object | None], timeout: float = 8.0):
        self._http_provider = http_provider
        self._timeout = float(timeout)

    def should_enrich(self, msg: IncomingMessage) -> bool:
        if msg.kind not in ENRICH_KINDS:
            return False
        return bool(item_id_of(msg))

    def enrich(self, msg: IncomingMessage) -> IncomingMessage:
        if not self.should_enrich(msg):
            return msg
        http = None
        try:
            http = self._http_provider()
        except Exception:
            http = None
        if http is None:
            return msg
        item_id = item_id_of(msg)
        try:
            detail = fetch_aweme_detail(http, item_id, timeout=self._timeout)
        except Exception as exc:  # 详情失败不影响原消息
            logger.debug("作品详情补全失败 %s: %s", item_id, exc)
            return msg
        if not detail or detail.get("error"):
            return msg
        return apply_aweme_detail(msg, detail)


__all__ = ["ENRICH_KINDS", "VideoEnricher", "apply_aweme_detail", "item_id_of"]

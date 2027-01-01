"""兼容入口：DouyinReceiver 现指向 Desktop Frontier 接收端。

旧 Web 接收端（frontier-im.douyin.com / aid=6383）已由 zhinjs/douyin-im 的
Desktop Frontier 协议（pbbp2 / wss://frontier100-normal.zijieapi.com/ws/v2）
取代；为保持既有 import 与构造契约兼容，本模块仅做别名导出。
"""
from __future__ import annotations

from ..frontier import (
    APP_KEY,
    FRONTIER_URL,
    FrontierReceiver,
    build_frontier_ws_url,
    compute_access_key,
)
from ..frontier import FrontierReceiver as DouyinReceiver

__all__ = [
    "APP_KEY",
    "FRONTIER_URL",
    "DouyinReceiver",
    "FrontierReceiver",
    "build_frontier_ws_url",
    "compute_access_key",
]

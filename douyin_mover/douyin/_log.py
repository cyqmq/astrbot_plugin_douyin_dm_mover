"""抖音适配器内部日志：不依赖 AstrBot，标准库 logging（应用层可接管）。"""

from __future__ import annotations

import logging

logger = logging.getLogger("douyin_mover.douyin")

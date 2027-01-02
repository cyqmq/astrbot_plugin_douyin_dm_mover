"""pytest 全局夹具：导入 tests.helpers 即装好 astrbot 桩（脱机环境可跑测试）。"""
from __future__ import annotations

import tests.helpers  # noqa: F401  - 导入即安装 astrbot 桩

"""pytest 全局夹具：导入 tests.helpers 即完成 astrbot 桩安装。"""
from __future__ import annotations

import pytest

from tests.helpers import FakeContext, FakeGateway, make_config, make_msg


@pytest.fixture
def fake_context() -> FakeContext:
    return FakeContext()


@pytest.fixture
def fake_gateway() -> FakeGateway:
    return FakeGateway()


@pytest.fixture
def msg_factory():
    return make_msg


@pytest.fixture
def config_factory():
    return make_config

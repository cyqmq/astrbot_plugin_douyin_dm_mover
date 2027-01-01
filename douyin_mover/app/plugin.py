"""插件入口的辅助：数据目录、装配服务、把后台线程的协程交给 AstrBot 事件循环、命令文案。

真正的 Star 插件类在仓库根目录的 main.py（AstrBot 按模块路径注册插件类，类必须定义在 main 模块里），
这里放它用到的逻辑，方便单测。
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from collections.abc import Awaitable, Callable
from typing import Any

from .config import schema_defaults
from .service import MoverService

logger = logging.getLogger("douyin_mover.plugin")

__all__ = [
    "DEFAULT_DATA_DIR",
    "build_service",
    "login_text",
    "logout_text",
    "make_submitter",
    "plugin_version",
    "reconnect_text",
    "recover_text",
    "resolve_data_dir",
    "status_text",
    "submit_code_text",
    "test_text",
]

DEFAULT_DATA_DIR = os.path.join("data", "plugin_data", "douyin_dm_mover")

_NOT_READY = "搬运插件还没有准备好，请稍后重试，或在 AstrBot 里重新加载插件。"
_SUBMIT_TIMEOUT = 30.0


# ----------------------------------------------------------------------
# 路径 / 版本
# ----------------------------------------------------------------------
def resolve_data_dir() -> str:
    """登录会话 / 数据文件的目录：锚定到 AstrBot 数据目录（data/plugin_data/douyin_dm_mover），
    插件更新/重装不会覆盖登录态。取不到 AstrBot 路径时回退到相对 data/dyf（绝对化）。"""
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_data_path

        target = os.path.join(str(get_astrbot_data_path()), "plugin_data", "douyin_dm_mover")
    except Exception:  # noqa: BLE001 - 取不到 AstrBot 数据目录时用默认位置
        target = os.path.abspath(DEFAULT_DATA_DIR)
    # 兼容旧版本：会话/设备存在相对 CWD 的 data/dyf，新目录为空时复制过来
    old = os.path.abspath(os.path.join("data", "dyf"))
    if os.path.isdir(old) and old != target:
        try:
            os.makedirs(target, exist_ok=True)
            for name in ("session.json", "device.json", "device_id.json"):
                src = os.path.join(old, name)
                dst = os.path.join(target, name)
                if os.path.isfile(src) and not os.path.isfile(dst):
                    shutil.copy2(src, dst)
        except Exception as exc:  # noqa: BLE001 - 迁移失败不阻断启动
            logger.warning("[douyin_mover] 旧登录态迁移失败：%s", exc)
    return target


def plugin_version(plugin_dir: str | None = None) -> str:
    """插件版本以 metadata.yaml 为唯一来源（读不到返回 0.0.0）。"""
    root = plugin_dir or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    meta = os.path.join(root, "metadata.yaml")
    try:
        with open(meta, encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith("version:"):
                    return line.split(":", 1)[1].strip().strip("'\"") or "0.0.0"
    except OSError:
        pass
    return "0.0.0"


# ----------------------------------------------------------------------
# 装配
# ----------------------------------------------------------------------
def make_submitter(loop: asyncio.AbstractEventLoop, timeout: float = _SUBMIT_TIMEOUT) -> Callable[[Awaitable[Any]], Any]:
    """把后台线程里的协程交给 AstrBot 事件循环执行并等结果（发送消息 / 告警用）。"""

    def submit(coro: Awaitable[Any]) -> Any:
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        return future.result(timeout=timeout)

    return submit


def build_service(
    context: Any,
    config: Any = None,
    *,
    submit: Callable[[Awaitable[Any]], Any] | None = None,
    plugin_dir: str | None = None,
    data_dir: str | None = None,
    **kwargs: Any,
) -> MoverService:
    """按插件配置装配 2.0 服务：数据目录用 AstrBot 数据目录，旧配置交给转换层，其余走默认（真实来源/去向）。"""
    target_dir = data_dir or resolve_data_dir()
    legacy = dict(config) if isinstance(config, dict) else {}
    schema = None
    if plugin_dir:
        schema = schema_defaults(os.path.join(plugin_dir, "_conf_schema.json")) or None
    return MoverService(
        target_dir,
        context=context,
        legacy_config=legacy,
        schema_defaults=schema,
        submit=submit,
        **kwargs,
    )


# ----------------------------------------------------------------------
# 命令文案（全部普通中文）
# ----------------------------------------------------------------------
def status_text(service: MoverService | None) -> str:
    if service is None:
        return _NOT_READY
    data = service.status()
    account = data["account"]
    receiver = data["receiver"]
    queue = data["queue"]
    counters = data["counters"]
    nickname = str(account.get("nickname") or "").strip()
    who = f"「{nickname}」" if nickname else ""
    account_line = f"抖音账号{who}：{account['state_text']}"
    if account.get("last_error") and account["state"] in ("needs_login", "reconnecting"):
        account_line += f"（{account['last_error']}）"
    lines = ["【抖音消息搬运】", account_line]
    if account.get("mfa_waiting"):
        lines.append(f"正在等待验证码：{account.get('mfa_mobile') or '请查看手机'}")
    lines.append(f"消息接收：{receiver['state_text']}")
    lines.append(f"待发送：{queue['pending']} 条；发送失败：{queue['failed']} 条")
    lines.append(
        "累计：收到 {received} 条，已转发 {forwarded} 条，失败 {failed} 条，补回 {recovered} 条".format(
            received=counters.get("received", 0),
            forwarded=counters.get("forwarded", 0),
            failed=counters.get("failed", 0),
            recovered=counters.get("recovered", 0),
        )
    )
    return "\n".join(lines)


def login_text(service: MoverService | None) -> tuple[str, str]:
    """开始扫码登录，返回 (给人看的文字, 二维码图片 base64 或空串)。"""
    if service is None:
        return _NOT_READY, ""
    res = service.request_qr()
    qr = res.get("qr") if isinstance(res.get("qr"), dict) else {}
    image = str(qr.get("image_base64") or "")
    url = str(qr.get("url") or "")
    if not res.get("ok"):
        return f"没有拿到登录二维码：{res.get('detail') or '请稍后再试'}", image
    detail = str(qr.get("detail") or "").strip() or "请用抖音 App 扫码登录"
    lines = [f"请用抖音 App 扫码登录：{detail}"]
    if not image and url:
        lines.append(f"二维码链接：{url}")
    lines.append("扫码并在手机上确认后，账号会自动上线并开始搬运；如果手机要求输入验证码，请用 /dyf code 验证码 提交。")
    return "\n".join(lines), image


def submit_code_text(service: MoverService | None, code: str) -> str:
    if service is None:
        return _NOT_READY
    if not str(code or "").strip():
        return "请把手机收到的验证码跟在命令后面，例如：/dyf code 123456"
    res = service.submit_login(code)
    return str(res.get("detail") or ("验证码已提交" if res.get("ok") else "验证码没有提交成功，请重试"))


def logout_text(service: MoverService | None) -> str:
    if service is None:
        return _NOT_READY
    res = service.logout()
    return str(res.get("detail") or "已退出登录")


def reconnect_text(service: MoverService | None) -> str:
    if service is None:
        return _NOT_READY
    res = service.reconnect()
    return str(res.get("detail") or "已重新连接")


def recover_text(service: MoverService | None) -> str:
    if service is None:
        return _NOT_READY
    res = service.recover_now()
    detail = str(res.get("detail") or "")
    if res.get("ok"):
        return f"补拉完成（只记录，不转发）：{detail}"
    return detail or "补拉没有完成，请稍后再试"


def test_text(service: MoverService | None, target: str) -> str:
    if service is None:
        return _NOT_READY
    _ok, detail = service.send_test(target)
    return detail

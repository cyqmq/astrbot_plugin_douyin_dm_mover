"""Dashboard 拆分公共纯函数与常量（自 dashboard.py 原样迁出）。"""
from __future__ import annotations

import base64
import io
import json
import os
import re

import qrcode


def _targets_of(r: dict) -> list[str]:
    """路由配置的 targets 列表（targets 优先，target 兼容旧配置）。"""
    ts = r.get("targets") or ([r.get("target")] if r.get("target") else [])
    return [str(t) for t in ts if t]


def _persist_templates_checked(cfg_path: str, cleaned: list) -> None:
    """读回验证 templates 落盘，失败原子直写（save_config 乐观锁/子进程可能静默跳过）。

    Raises:
        Exception: 读回与直写均失败时向上抛（由调用方处理）。
    """
    try:
        with open(cfg_path, encoding="utf-8-sig") as _f:
            on_disk = json.load(_f)
        if (on_disk.get("templates") or []) != cleaned:
            raise ValueError("templates 未落盘")
    except Exception:
        try:
            with open(cfg_path, encoding="utf-8-sig") as _f:
                data = json.load(_f)
        except Exception:
            data = {}
        data["templates"] = cleaned
        data["template_version"] = 2
        tmp = f"{cfg_path}.tmp"
        with open(tmp, "w", encoding="utf-8-sig") as _f:
            json.dump(data, _f, ensure_ascii=False, indent=2)
            _f.flush()
        os.replace(tmp, cfg_path)


_PLACEHOLDER_RE = re.compile(r"(?<!\{)\{([^{}]+)\}(?!\})")
_ALLOWED_PLACEHOLDERS = {"source", "peer_name", "time", "title", "desc", "link", "image_url"}


def _bad_placeholders(content: str) -> list[str]:
    """返回内容中非法占位符列表（跳过 {{ }} 转义；空=全部合法）。"""
    bad = []
    for m in _PLACEHOLDER_RE.finditer(content):
        key = m.group(1).strip()
        if key not in _ALLOWED_PLACEHOLDERS:
            bad.append(key)
    return bad


def _route_diff(old_list, new_list) -> list[str]:
    """路由表结构化 diff（按 name 匹配）：增/删/目标变更/来源连接±/类型±；忽略 pos。

    返回人类可读行列表（不含 [dyf] 前缀），供 config_set 逐条日志。
    """
    old = {r.get("name"): r for r in old_list or [] if isinstance(r, dict) and r.get("name")}
    new = {r.get("name"): r for r in new_list or [] if isinstance(r, dict) and r.get("name")}
    lines: list[str] = []
    for name, nr in new.items():
        if name not in old:
            lines.append(f'+ 路由 "{name}" → {", ".join(_targets_of(nr)) or "未连接目标"}')
            continue
        orr = old[name]
        ot = _targets_of(orr)
        nt = _targets_of(nr)
        if ot != nt:
            lines.append(
                f'~ 路由 "{name}" 目标: {", ".join(ot) or "(无)"} → {", ".join(nt) or "(无)"}'
            )
        om = orr.get("match") or {}
        nm = nr.get("match") or {}
        oinc = set(om.get("senders_include") or [])
        ninc = set(nm.get("senders_include") or [])
        for u in sorted(ninc - oinc, key=str):
            lines.append(f'~ 路由 "{name}" 来源 +{u}')
        for u in sorted(oinc - ninc, key=str):
            lines.append(f'~ 路由 "{name}" 来源 -{u}')
        otypes = set(om.get("types") or [])
        ntypes = set(nm.get("types") or [])
        for t in sorted(ntypes - otypes, key=str):
            lines.append(f'~ 路由 "{name}" 类型 +{t}')
        for t in sorted(otypes - ntypes, key=str):
            lines.append(f'~ 路由 "{name}" 类型 -{t}')
    for name in old:
        if name not in new:
            lines.append(f'- 路由 "{name}"')
    return lines


def _qr_data_url(content: str) -> str | None:
    """把二维码内容渲染成 PNG data URL；失败返回 None。"""
    try:
        img = qrcode.make(content)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/png;base64,{b64}"
    except Exception:
        return None


def validate_layout(layout, blocks=None) -> str | None:
    """校验画布布局 {id: {x,y,w,h}}；非法返回错误串，合法返回 None。

    约定（D3）：x/y 非负整数（gridstack 可拖出）、h 恒 1。
    类型感知：button 唯一可 w∈{1,2}（映射 ActionRow 可同行）；非按钮恒 w==2
    （QQ 全宽垂直堆叠，画布预览恒一致——非按钮不可缩是平台物理上限）。
    不校验 id 归属：layout 可能残留已删积木 key，前端回填时 filter（残留 id 按非按钮 w==2）。
    """
    if not isinstance(layout, dict):
        return "layout 必须是对象"
    type_of: dict = {}
    for b in blocks or []:
        if isinstance(b, dict) and b.get("id"):
            type_of[str(b["id"])] = b.get("type")
    for bid, pos in layout.items():
        if not isinstance(pos, dict):
            return f"layout[{bid}] 必须是对象"
        for k in ("x", "y", "w", "h"):
            v = pos.get(k)
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                return f"layout[{bid}].{k} 必须是非负整数"
        if type_of.get(str(bid)) == "button":
            if pos.get("w", 2) not in (1, 2):
                return f"layout[{bid}].w 必须为 1 或 2（整行/半行）"
        elif pos.get("w", 2) != 2:
            return f"layout[{bid}].w 必须为 2（非按钮积木恒整行）"
        if pos.get("h", 1) != 1:
            return f"layout[{bid}].h 恒为 1"
    return None


def _is_video_block(b: dict) -> bool:
    """视频块：主线 type=='video'；扁平卡 kind in (video, video_url)（无 data 且有 kind）。"""
    if not isinstance(b, dict):
        return False
    if b.get("type") == "video":
        return True
    return b.get("data") is None and b.get("kind") in ("video", "video_url")


def _is_flat_block(b: dict) -> bool:
    """扁平卡：无 data 且有 kind。"""
    return isinstance(b, dict) and b.get("data") is None and b.get("kind") is not None


def _is_flat_template(tpl: dict) -> bool:
    """扁平模板：blocks 全为扁平卡或空（无主线 data 块）。"""
    blocks = (tpl or {}).get("blocks") or []
    return all(_is_flat_block(b) for b in blocks)


def _block_order_key(b: dict, idx: int):
    """排序键：扁平卡按行序（y, x）对齐测试页视觉顺序；主线 data 积木按数组序。"""
    if b.get("data") is None and b.get("kind") is not None:
        return (int(b.get("y") or 0), int(b.get("x") or 0))
    return (idx, 0)

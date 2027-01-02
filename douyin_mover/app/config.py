"""2.0 数据目录配置：rules.json / settings.json / targets.json / templates.json 的读写。

- 2.0 的设置以数据目录的 settings.json 为唯一来源（默认值来自 core.defaults，文件里只保存改过的项）；
  AstrBot 插件配置（插件配置页 / 旧版 _conf_schema.json 那套）只作为旧数据转换的输入，不参与 2.0 运行；
- 规则存 rules.json（结构：{"version": 1, "routes": [...]}），规则的目标项引用目标资源
  （{"target_id": "tgt_…", "template_id": "tpl_…"}），运行时由 targets.json 解析成实际发送目标；
- 目标资源存 targets.json（{"version": 1, "targets": [...]}），模板存 templates.json
  （{"version": 1, "templates": [...]}）；内置默认模板不落盘，永远可用；
- 原子写入（先写临时文件再改名），写到一半断电不会留下半个文件；
- 文件损坏（读不出来或格式不对）时改名为 <文件名>.broken-<时间> 留证，再用默认值继续，不静默丢；
- 保存前校验（core.validate / core.templates），不通过抛 ConfigError（带中文问题列表）。
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core import defaults
from ..core.model import Route, TargetRef, TargetResource, Template, target_key_of
from ..core.templates import (
    DEFAULT_TEMPLATE_ID,
    default_template,
    split_issues,
    validate_template,
)
from ..core.validate import validate_routes, validate_settings, validate_targets

logger = logging.getLogger("douyin_mover.config")

__all__ = [
    "ConfigError",
    "ConfigStore",
    "resolve_route_targets",
    "schema_defaults",
    "templates_map",
]

RULES_FILE = "rules.json"
SETTINGS_FILE = "settings.json"
TARGETS_FILE = "targets.json"
TEMPLATES_FILE = "templates.json"

normalize_settings = defaults.normalize_settings


class ConfigError(ValueError):
    """配置校验没通过：issues 是给人看的中文问题列表。"""

    def __init__(self, issues: list[str], detail: str = "", problems: list[dict[str, Any]] | None = None):
        self.issues = [str(x) for x in (issues or [])]
        self.problems = [dict(p) for p in (problems or [])]
        super().__init__(detail or "；".join(self.issues) or "配置不正确")


def templates_map(custom: list[Template] | None) -> dict[str, Template]:
    """全部可用模板：内置默认模板 + 用户模板（同 id 时用户模板优先，但不允许覆盖内置 id）。"""
    out: dict[str, Template] = {DEFAULT_TEMPLATE_ID: default_template()}
    for tpl in custom or []:
        if tpl.id and tpl.id != DEFAULT_TEMPLATE_ID:
            out[tpl.id] = tpl
    return out


class ConfigStore:
    """数据目录里 rules.json / settings.json / targets.json / templates.json 的读写（线程安全）。"""

    def __init__(self, data_dir: str | os.PathLike, *, clock: Callable[[], float] = time.time):
        self._dir = Path(data_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._lock = threading.RLock()
        # 本次打开以来发现损坏并留证备份的文件名（给日志 / 测试看）
        self.repaired: list[str] = []

    @property
    def data_dir(self) -> Path:
        return self._dir

    @property
    def rules_path(self) -> Path:
        return self._dir / RULES_FILE

    @property
    def settings_path(self) -> Path:
        return self._dir / SETTINGS_FILE

    @property
    def targets_path(self) -> Path:
        return self._dir / TARGETS_FILE

    @property
    def templates_path(self) -> Path:
        return self._dir / TEMPLATES_FILE

    # ------------------------------------------------------------------
    # 读
    # ------------------------------------------------------------------
    def load_routes(self, targets: dict[str, TargetResource] | None = None) -> list[Route]:
        """读取规则；文件不存在返回空列表，损坏时留证备份后返回空列表。

        targets：目标资源表（id → 目标）；传了就顺便把规则里的目标引用解析成实际发送目标
        （草稿目标、已停用目标不解析，不会发出去）。
        """
        with self._lock:
            ok, data = self._read_json(self.rules_path)
            if not ok:
                return []
            if data is None:
                return []
            if isinstance(data, dict):
                raw = data.get("routes")
            else:
                raw = data
            if not isinstance(raw, list):
                self._backup_broken(self.rules_path)
                return []
            routes: list[Route] = []
            for item in raw:
                if not isinstance(item, dict):
                    continue
                if not str(item.get("id") or "").strip():
                    continue
                if not str(item.get("name") or "").strip():
                    continue
                route = Route.from_dict(item)
                if targets is not None:
                    resolve_route_targets(route, targets)
                if not route.targets and not route.target_refs:
                    continue
                routes.append(route)
            return routes

    def load_settings(self) -> dict[str, Any]:
        """读取设置：默认值 ← settings.json 里校验通过的项；损坏时留证备份后用默认值。"""
        merged = defaults.default_settings()
        with self._lock:
            ok, data = self._read_json(self.settings_path)
            if not ok or data is None:
                return merged
            raw = data.get("settings") if isinstance(data, dict) else None
            if not isinstance(raw, dict):
                self._backup_broken(self.settings_path)
                return merged
            for key, value in raw.items():
                if key not in merged:
                    continue
                if validate_settings({key: value}):
                    logger.warning("[douyin_mover] 设置项 %s 的值不正确，已用默认值", key)
                    continue
                merged[key] = copy.deepcopy(value)
            return normalize_settings(merged)

    def load_targets(self) -> list[TargetResource]:
        """读取目标资源；文件不存在或损坏返回空列表。"""
        with self._lock:
            ok, data = self._read_json(self.targets_path)
            if not ok or data is None:
                return []
            raw = data.get("targets") if isinstance(data, dict) else data
            if not isinstance(raw, list):
                self._backup_broken(self.targets_path)
                return []
            out: list[TargetResource] = []
            seen: set[str] = set()
            for item in raw:
                if not isinstance(item, dict):
                    continue
                tid = str(item.get("id") or "").strip()
                if not tid or tid in seen:
                    continue
                seen.add(tid)
                out.append(TargetResource.from_dict(item))
            return out

    def load_templates(self) -> list[Template]:
        """读取用户模板（不含内置默认模板）；文件不存在或损坏返回空列表。"""
        with self._lock:
            ok, data = self._read_json(self.templates_path)
            if not ok or data is None:
                return []
            raw = data.get("templates") if isinstance(data, dict) else data
            if not isinstance(raw, list):
                self._backup_broken(self.templates_path)
                return []
            out: list[Template] = []
            seen: set[str] = set()
            for item in raw:
                if not isinstance(item, dict):
                    continue
                tpl = Template.from_dict(item)
                if tpl.id == DEFAULT_TEMPLATE_ID or tpl.id in seen:
                    continue
                seen.add(tpl.id)
                out.append(tpl)
            return out

    # ------------------------------------------------------------------
    # 写
    # ------------------------------------------------------------------
    def save_routes(
        self,
        routes: Any,
        *,
        platform_ids: set[str] | None = None,
        targets: dict[str, TargetResource] | None = None,
        templates: dict[str, Template] | None = None,
        platform_types: dict[str, str] | None = None,
        mode: str = "enable",
        validate: bool = True,
    ) -> list[Route]:
        """校验并保存规则（整体替换）；校验不通过抛 ConfigError。

        validate=False：跳过整表校验，只解析并写入（用于「单条规则保存 / 删除 / 排序」——
        调用方已经单独校验过被改的那一条，其它规则原样保留，不因为它们此刻有问题就连带保存失败）。
        """
        raw = [r.to_dict() if isinstance(r, Route) else r for r in (routes or [])] if isinstance(routes, list) else routes
        if validate:
            issues = validate_routes(
                raw,
                platform_ids,
                targets=targets,
                templates=templates,
                platform_types=platform_types,
                mode=mode,
            )
            if issues:
                raise ConfigError(issues)
        elif not isinstance(raw, list):
            raise ConfigError(["规则列表格式不正确"])
        parsed: list[Route] = []
        for item in raw:
            route = Route.from_dict(item)
            if targets is not None:
                resolve_route_targets(route, targets)
            parsed.append(route)
        payload = {"version": defaults.DATA_VERSION, "routes": [r.to_dict() for r in parsed]}
        with self._lock:
            self._write_json(self.rules_path, payload)
        return parsed

    def save_settings(self, settings: Any) -> dict[str, Any]:
        """校验并保存设置（整份覆盖）；校验不通过抛 ConfigError，返回实际保存的完整设置。"""
        if not isinstance(settings, dict):
            raise ConfigError(["设置格式不正确"])
        issues = validate_settings(settings)
        if issues:
            raise ConfigError(issues)
        merged = defaults.default_settings()
        for key, value in settings.items():
            if key in merged:
                merged[key] = copy.deepcopy(value)
        merged = normalize_settings(merged)
        payload = {"version": defaults.DATA_VERSION, "settings": merged}
        with self._lock:
            self._write_json(self.settings_path, payload)
        return merged

    def save_targets(
        self,
        targets: Any,
        *,
        platform_ids: set[str] | None = None,
        platform_types: dict[str, str] | None = None,
    ) -> list[TargetResource]:
        """校验并保存目标资源（整体替换）；校验不通过抛 ConfigError。"""
        raw = (
            [t.to_dict() if isinstance(t, TargetResource) else t for t in (targets or [])]
            if isinstance(targets, list)
            else targets
        )
        issues = validate_targets(raw, platform_ids=platform_ids, platform_types=platform_types)
        if issues:
            raise ConfigError(issues)
        parsed = [TargetResource.from_dict(r) for r in raw]
        payload = {"version": defaults.DATA_VERSION, "targets": [t.to_dict() for t in parsed]}
        with self._lock:
            self._write_json(self.targets_path, payload)
        return parsed

    def save_templates(self, templates: Any) -> list[Template]:
        """校验并保存用户模板（整体替换）；硬错误抛 ConfigError（带积木定位），软警告允许保存。"""
        if not isinstance(templates, list):
            raise ConfigError(["模板列表格式不正确"])
        raw = [t.to_dict() if isinstance(t, Template) else t for t in templates]
        issues: list[str] = []
        problems: list[dict[str, Any]] = []
        seen: set[str] = set()
        parsed: list[Template] = []
        for item in raw:
            tpl = Template.from_dict(item)
            if tpl.id == DEFAULT_TEMPLATE_ID:
                issues.append("内置默认模板不能修改，请复制后再改")
                continue
            if tpl.id in seen:
                issues.append(f"模板 id 重复：{tpl.id}")
                continue
            seen.add(tpl.id)
            errors, _warnings = split_issues(validate_template(tpl))
            for err in errors:
                issues.append(f"模板「{tpl.name or tpl.id}」：{err.get('message', '')}")
                problems.append({**err, "template_id": tpl.id, "template_name": tpl.name})
            parsed.append(tpl)
        if issues:
            raise ConfigError(issues, problems=problems)
        payload = {"version": defaults.DATA_VERSION, "templates": [t.to_dict() for t in parsed]}
        with self._lock:
            self._write_json(self.templates_path, payload)
        return parsed

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _read_json(self, path: Path) -> tuple[bool, Any]:
        """返回 (文件是否完好, 内容)；文件不存在算完好但内容为 None。"""
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return True, None
        except OSError as exc:
            logger.warning("[douyin_mover] 读取 %s 失败：%s", path.name, exc)
            return False, None
        try:
            return True, json.loads(text)
        except ValueError:
            logger.warning("[douyin_mover] %s 内容损坏，已备份留证", path.name)
            self._backup_broken(path)
            return False, None

    def _backup_broken(self, path: Path) -> None:
        """把损坏的文件改名留证（<文件名>.broken-<时间>），不覆盖旧备份。"""
        if not path.exists():
            return
        stamp = datetime.fromtimestamp(self._clock()).strftime("%Y%m%d-%H%M%S")
        target = path.with_name(f"{path.name}.broken-{stamp}")
        n = 2
        while target.exists():
            target = path.with_name(f"{path.name}.broken-{stamp}-{n}")
            n += 1
        try:
            os.replace(path, target)
            self.repaired.append(target.name)
        except OSError as exc:
            logger.warning("[douyin_mover] 备份损坏文件 %s 失败：%s", path.name, exc)

    def _write_json(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)


def resolve_route_targets(route: Route, targets: dict[str, TargetResource]) -> None:
    """把规则里的目标引用解析成实际发送目标 + 每个目标的模板 id。"""
    if not route.target_refs and route.targets:
        # 旧式内嵌目标（还没转成目标资源引用）：原样保留，不做草稿 / 停用过滤
        return
    resolved: list[TargetRef] = []
    templates_for: dict[str, str] = {}
    seen: set[str] = set()
    for ref in route.target_refs:
        res = targets.get(ref.target_id)
        if res is None or res.is_draft() or not res.enabled:
            continue
        tref = res.ref()
        key = target_key_of(tref)
        if key in seen:
            continue
        seen.add(key)
        resolved.append(tref)
        templates_for[key] = ref.template_id or res.default_template_id or ""
    route.targets = resolved
    route.target_templates = templates_for


def schema_defaults(schema_path: str | os.PathLike) -> dict[str, Any]:
    """读取 AstrBot 插件配置 schema（_conf_schema.json）里各项的默认值。

    用途：判断旧配置是不是「还是出厂默认值」，默认值不算用户数据，不需要转换。
    读不到或格式不对返回空字典（调用方会按「有旧配置就转换」处理）。
    """
    try:
        data = json.loads(Path(schema_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, Any] = {}
    for key, item in data.items():
        if isinstance(item, dict) and "default" in item:
            out[str(key)] = copy.deepcopy(item.get("default"))
    return out

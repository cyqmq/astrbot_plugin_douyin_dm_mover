"""Dashboard API：配置读取/保存与诊断接口。"""
from __future__ import annotations

from astrbot.api import logger

from .helpers import _route_diff


class ConfigMixin:
    @staticmethod
    def _load_schema() -> dict:
        import json as _json
        import os

        path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "_conf_schema.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                return _json.load(f)
        except Exception:
            return {}

    def _diagnose_config(self) -> dict:
        """配置落盘/读回特征对比（诊断路由丢失）：免手动翻文件。"""
        import json as _json
        import os

        schema_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "_conf_schema.json",
        )
        schema_has_routes = False
        try:
            with open(schema_path, "r", encoding="utf-8") as f:
                schema_has_routes = "routes" in (_json.load(f) or {})
        except Exception:
            pass
        config_path = getattr(self._config_obj, "config_path", "") or ""
        disk_path = ""
        disk_routes = -1  # -1 = 文件不存在
        if config_path and os.path.exists(config_path):
            disk_path = str(config_path)
            try:
                # AstrBot save_config 写盘是 utf-8-sig（带 BOM）——用 utf-8 读会报
                # Unexpected UTF-8 BOM 误判"解析失败"（disk_routes=-2），改用 utf-8-sig
                with open(config_path, "r", encoding="utf-8-sig") as f:
                    disk_routes = len((_json.load(f) or {}).get("routes") or [])
            except Exception:
                disk_routes = -2  # 解析失败
        runtime_routes = len(self.fm.config.get("routes") or [])
        return {
            "schema_has_routes": schema_has_routes,
            "disk_path": disk_path,
            "disk_routes": disk_routes,
            "runtime_routes": runtime_routes,
        }

    def _log_config_diagnose(self, stage: str) -> None:
        d = self._diagnose_config()
        logger.info(
            f"[dyf] 配置诊断({stage}): schema_routes={d['schema_has_routes']} "
            f"disk={d['disk_path'] or '(无)'} disk_routes={d['disk_routes']} "
            f"runtime_routes={d['runtime_routes']}"
        )

    async def config_get(self):
        """读取当前配置与 schema（配置页渲染表单用）。"""
        return {"config": dict(self.fm.config), "schema": self._load_schema()}

    async def config_set(self):
        """保存配置：合并更新到运行配置并写回 AstrBot 配置，提示重载生效。"""
        try:
            from astrbot.api.web import request as web_request

            data = await web_request.json(default={}) or {}
        except Exception:
            data = {}
        updates = (data or {}).get("config") or {}
        if not isinstance(updates, dict) or not updates:
            return {"ok": False, "detail": "缺少 config 更新"}
        cfg = self.fm.config
        old_backend = str(cfg.get("login_backend") or "")
        old_routes = None
        if "routes" in updates:
            import copy
            old_routes = copy.deepcopy(cfg.get("routes") or [])
        for k, v in updates.items():
            cfg[k] = v
        if "login_backend" in updates:
            new_backend = str(updates.get("login_backend") or "")
            if new_backend != old_backend:
                logger.info(
                    f"[dyf] 登录后端变更: {old_backend or '(空)'} -> {new_backend}（需重载插件生效，重载后登录卡片显示生效值）"
                )
        if "routes" in updates:
            for line in _route_diff(old_routes, updates.get("routes") or []):
                logger.info(f"[dyf] {line}")
            # 连线状态：每次保存 routes 都打印每条路由的 targets，便于确认连线是否落盘
            for r in updates.get("routes") or []:
                if isinstance(r, dict) and r.get("name"):
                    tg = [t for t in (r.get("targets") or []) if t] or (
                        [r["target"]] if r.get("target") else []
                    )
                    logger.info(
                        f"[dyf] 路由 {r['name']!r} 连线状态: targets={tg or '空'} ({len(tg)} 个目标)"
                    )
            # 完整路由配置：确认落盘的 senders/groups/types/targets
            for _rt in updates.get("routes") or []:
                if not isinstance(_rt, dict):
                    continue
                _m = _rt.get("match") or {}
                logger.info(
                    f"[dyf] 保存路由 '{_rt.get('name')}' types={_m.get('types')} senders={_m.get('senders_include')} "
                    f"groups={_m.get('groups_include')} targets={_rt.get('targets') or ([_rt.get('target')] if _rt.get('target') else [])}"
                )
            # 路由即时生效：router 只在 __init__ 建一次，更新 routes 后需重建
            from dyf_core.router import RouteResolver, _migrate_tgt_cards

            _migrate_tgt_cards(updates)   # 路由级 → 连接级迁移（幂等，写回 updates → 本体同步）
            self.fm.router = RouteResolver(updates.get("routes") or [], updates.get("template_cards"))
        logger.info(f"[dyf] 配置已更新: {sorted(str(k) for k in updates)}")
        if self._config_obj is not None:
            # 同步写本体（AstrBotConfig 是 dict 子类）：cfg=dict(config) 是副本，
            # 仅改副本会让重载后读回旧值（路由回滚）；update 本体后重载读回正确配置。
            try:
                self._config_obj.update(updates)
            except Exception as e:
                logger.warning(f"[dyf] 同步本体配置失败: {e}")
            save = getattr(self._config_obj, "save_config", None)
            if save is not None:
                try:
                    save()
                except Exception as e:
                    # 诊断：save_config 抛但没打 [dyf] 日志（用户日志空）——带异常详情 + config_path
                    cfg_path = getattr(self._config_obj, "config_path", "") or ""
                    logger.warning(
                        f"[dyf] save_config 异常: {e!r} config_path={cfg_path!r}"
                    )
                    return {
                        "ok": False,
                        "detail": f"配置保存失败: {e}（config_path={cfg_path or '空'}）",
                    }
                self._log_config_diagnose("落盘后")
        # 配置已落盘；no_reload 用于实时静默保存（避免高频自动重载），否则自动重载插件使深层代码/运行时配置生效
        if not bool((data or {}).get("no_reload")):
            self._schedule_reload()
        return {"ok": True, "detail": "已保存并自动重载插件，稍候生效" if not bool((data or {}).get("no_reload")) else "已保存"}

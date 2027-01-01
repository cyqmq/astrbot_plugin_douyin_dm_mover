"""Dashboard API：目标平台实例、群列表与活跃 UMO 接口。"""
from __future__ import annotations

from astrbot.api import logger


class TargetsMixin:
    async def umos(self):
        """已记录会话 UMO 列表（AstrBot SessionManagementService.list_active_umos）。

        进程内调会话服务，免 Dashboard token（不会 401）；display_name 缺失回退完整 umo。
        """
        try:
            from astrbot.api.web import request as web_request

            # proxy 无 app → 取原始 FastAPI request（PluginRequest._request），
            # 与 AstrBot get_service 同一路径：request.app.state.services.sessions
            raw_req = getattr(web_request, "_request", None)
            app = getattr(raw_req, "app", None) if raw_req is not None else None
            services = (
                getattr(getattr(app, "state", None), "services", None)
                if app is not None
                else None
            )
            sessions = getattr(services, "sessions", None)
            if sessions is None or not hasattr(sessions, "list_active_umos"):
                return {"umos": [], "detail": "无 sessions.list_active_umos 服务"}
            raw = await sessions.list_active_umos()  # list_active_umos 是 async
            items = raw.get("umo_infos") or raw.get("umos") or [] if isinstance(raw, dict) else (raw or [])
            infos = []
            for it in items:
                if isinstance(it, dict):
                    umo = str(it.get("umo") or it.get("umo_str") or "")
                    name = str(it.get("display_name") or it.get("name") or "")
                else:
                    umo = str(getattr(it, "umo", "") or "")
                    name = str(getattr(it, "display_name", "") or "")
                if umo:
                    infos.append({"umo": umo, "display_name": name or umo})
            return {"umos": infos}
        except Exception as e:
            logger.warning(f"[dyf] 获取活跃 UMO 失败: {e}")
            return {"umos": [], "detail": str(e)}

    async def platforms(self):
        """已加载的平台实例列表（多实例级联选择）。

        返回 [{id, type, name}]：id=实例唯一标识（UMO 前缀），type=适配器类型（aiocqhttp/qq_official），
        name=用户友好名。平台管理器不可用时返回空并附 detail。
        """
        try:
            ctx = getattr(self, "context", None)
            pm = getattr(ctx, "platform_manager", None)
            if pm is None:
                return {"platforms": [], "detail": "当前 AstrBot 版本无 platform_manager，请手动填写适配器"}
            insts = pm.get_insts()
            out = []
            for p in insts or []:
                meta = getattr(p, "metadata", None) or getattr(p, "meta", None) or {}
                if isinstance(meta, dict):
                    pid = meta.get("id") or ""
                    ptype = meta.get("type") or ""
                    name = meta.get("name") or ""
                else:
                    pid = getattr(meta, "id", None) or ""
                    ptype = getattr(meta, "type", None) or ""
                    name = getattr(meta, "name", None) or ""
                pid = str(pid or "")
                if not pid:
                    # 无 metadata 的适配器（如 qq_official：Platform.__init__ 不设 self.metadata）
                    # 回退实例 config.id（manager.load_platform 用 platform_config["id"] 作实例标识），
                    # 否则被 continue 丢弃 → 目标卡永远无该平台（配了也读不到 id）
                    pcfg = getattr(p, "config", None) or {}
                    if isinstance(pcfg, dict):
                        pid = str(pcfg.get("id") or "")
                        ptype = ptype or str(pcfg.get("type") or "")
                        name = name or str(pcfg.get("name") or "")
                    if not pid:
                        continue
                # 高级目标卡（advanced_target_cards）开启才显示 webchat（网页聊天，默认隐藏）
                show_all = bool(
                    (getattr(self, "fm", None) and self.fm.config or {}).get(
                        "advanced_target_cards", False
                    )
                )
                if not show_all and (pid == "webchat" or str(ptype).lower() == "webchat"):
                    continue
                out.append({"id": pid, "type": str(ptype or ""), "name": str(name or ptype or pid)})
            return {"platforms": out}
        except Exception as e:
            logger.warning(f"[dyf] 获取平台实例列表失败: {e}")
            return {"platforms": [], "detail": f"获取平台实例列表失败: {e}"}

    async def groups(self):
        """机器人可访问的群列表（AstrBot 适配器统一 get_group_list）。

        可选 ?platform_id=<实例id> 按指定平台实例拉取；未指定则回退统一 context.get_group_list()。
        返回 [{group_id, group_name}]；平台/版本不支持时优雅降级为手动输入。
        """
        try:
            from astrbot.api.web import request as web_request
            q = getattr(web_request, "args", None)
            platform_id = str(q.get("platform_id") or "") if q else ""
        except Exception:
            platform_id = ""
        try:
            ctx = getattr(self, "context", None)
            raw = None
            detail = ""
            if platform_id:
                pm = getattr(ctx, "platform_manager", None)
                inst = None
                if pm is not None:
                    for p in pm.get_insts() or []:
                        meta = getattr(p, "metadata", None) or getattr(p, "meta", None) or {}
                        pid = (meta.get("id") if isinstance(meta, dict) else getattr(meta, "id", None)) or ""
                        if str(pid or "") == platform_id:
                            inst = p
                            break
                if inst is None:
                    return {"groups": [], "detail": f"未找到平台实例 {platform_id}"}
                # 实例级群列表：多来源防御性尝试
                for attr in ("get_group_list", "fetch_group_list"):
                    fn = getattr(inst, attr, None)
                    if fn is not None:
                        try:
                            raw = await fn()
                            break
                        except Exception as e:
                            detail = f"实例 {attr} 失败: {e}"
                if raw is None:
                    helper = getattr(inst, "helper", None) or getattr(inst, "platform_helper", None)
                    fn = getattr(helper, "get_group_list", None) if helper else None
                    if fn is not None:
                        try:
                            raw = await fn()
                        except Exception as e:
                            detail = f"实例 helper 失败: {e}"
            if raw is None:
                gl = getattr(ctx, "get_group_list", None)
                if gl is None:
                    return {"groups": [], "detail": "当前 AstrBot 版本无 get_group_list，请手动输入群号"}
                raw = await gl()
            groups = []
            for item in raw or []:
                if isinstance(item, dict):
                    gid = item.get("group_id") or item.get("id") or item.get("group_id_str")
                    name = item.get("group_name") or item.get("name") or ""
                else:
                    gid = getattr(item, "group_id", None) or getattr(item, "id", None)
                    name = getattr(item, "group_name", None) or getattr(item, "name", None) or ""
                if gid:
                    groups.append({"group_id": str(gid), "group_name": str(name or "")})
            if not groups and detail:
                return {"groups": groups, "detail": detail}
            return {"groups": groups}
        except Exception as e:
            logger.warning(f"[dyf] 获取群列表失败: {e}")
            return {"groups": [], "detail": f"获取群列表失败: {e}"}

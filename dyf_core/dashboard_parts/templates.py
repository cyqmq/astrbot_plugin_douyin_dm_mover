"""Dashboard API：推送模板、积木渲染预览、草稿与发布接口。"""
from __future__ import annotations

import asyncio
import json
import os
import time

from astrbot.api import logger

from dyf_core.model import validate_block

from .helpers import (
    _block_order_key,
    _is_flat_template,
    _is_video_block,
    _persist_templates_checked,
    validate_layout,
)


class TemplatesMixin:
    async def _purge_legacy_templates(self) -> None:
        """一次性清理旧主线 data 块模板：只留扁平模板（blocks 全扁平卡或空）。

        测试页体系下旧主线 data 块模板会在测试页 A 区错乱显示（syncCards 无迁移逻辑），
        且转发走 data 渲染（_render_blocks data 分支）；用户已授权抛弃旧版模板。
        幂等：仅当存在被移除模板时写回 config（save_config + _persist_templates_checked 兜底）。
        """
        tpls = self.fm.config.get("templates") or []
        kept = [t for t in tpls if _is_flat_template(t)]
        if len(kept) == len(tpls):
            return
        self.fm.config["templates"] = kept
        if self._config_obj is not None:
            try:
                self._config_obj.update({"templates": kept})
                save = getattr(self._config_obj, "save_config", None)
                if save is not None:
                    save()
                cfg_path = getattr(self._config_obj, "config_path", "") or ""
                if cfg_path and os.path.isfile(cfg_path):
                    await asyncio.to_thread(_persist_templates_checked, cfg_path, kept)
            except Exception as e:
                logger.warning(f"[dyf] 旧模板清理落盘失败: {e!r}")
        logger.info(f"[dyf] 已清理旧主线 data 块模板: {len(tpls) - len(kept)} 个")

    async def templates_get(self):
        """读取推送模板列表 + 相关配置（编辑器加载用）。"""
        await self._purge_legacy_templates()
        return {
            "ok": True,
            "templates": self.fm.config.get("templates") or [],
            "markdown_enabled": bool(self.fm.config.get("markdown_enabled", True)),
            "sanitize_body": bool(self.fm.config.get("sanitize_body", True)),
            "max_message_length": int(self.fm.config.get("max_message_length", 1000) or 0),
        }

    async def templates_set(self):
        """保存推送模板：积木类型白名单 + block 结构校验，非法拒绝（400 语义走 detail）。"""
        try:
            from astrbot.api.web import request as web_request

            data = await web_request.json(default={}) or {}
        except Exception:
            data = {}
        templates = data.get("templates")
        if not isinstance(templates, list):
            return {"ok": False, "detail": "templates 必须是列表"}
        seen: set[str] = set()
        cleaned = []
        for t in templates:
            if not isinstance(t, dict):
                return {"ok": False, "detail": "模板项必须是对象"}
            tid = str(t.get("id") or "").strip()
            name = str(t.get("name") or "").strip()
            blocks = t.get("blocks")
            if not tid or not name:
                return {"ok": False, "detail": "模板 id/name 不能为空"}
            if tid in seen:
                return {"ok": False, "detail": f"模板 id 重复: {tid}"}
            seen.add(tid)
            if not isinstance(blocks, list):
                return {"ok": False, "detail": f"模板「{name}」blocks 必须是列表"}
            for b in blocks:
                err = validate_block(b)
                if err:
                    return {"ok": False, "detail": f"模板「{name}」: {err}"}
            # 视频块最多 1 个且必须在首位/末位（拆两条消息，顺序决定先后）
            # 扁平卡（kind video/video_url）也受此约束：_chains_from_markdown 只拆一个视频。
            vids = [(i, b) for i, b in enumerate(blocks) if _is_video_block(b)]
            if len(vids) > 1:
                return {"ok": False, "detail": f"模板「{name}」视频块最多 1 个（拆两条消息）"}
            if vids:
                order = sorted(range(len(blocks)), key=lambda i: _block_order_key(blocks[i], i))
                if order[0] != vids[0][0] and order[-1] != vids[0][0]:
                    return {"ok": False, "detail": f"模板「{name}」视频块只能在第一位或最后一位"}
            # 按钮每行 ≤5（QQ 官方上限；扁平卡按 y 同行，前端 rowViolation 已强制，后端双保险）
            # 防外部导入/手改 config 突破上限；主线按钮同行由前端 layout 分组，此处不重复校验。
            btn_rows: dict = {}
            for b in blocks:
                if (
                    isinstance(b, dict) and b.get("type") == "button"
                    and b.get("data") is None and b.get("kind") is not None
                ):
                    row = int(b.get("y") or 0)
                    btn_rows[row] = btn_rows.get(row, 0) + 1
                    if btn_rows[row] > 5:
                        return {"ok": False, "detail": f"模板「{name}」按钮每行最多 5 个"}
            # 画布布局可选（内嵌对象键，随模板项存；None 不存/不覆盖，旧模板/外部导入无 layout 兼容）
            layout = t.get("layout")
            if layout is not None:
                err = validate_layout(layout, blocks)
                if err:
                    return {"ok": False, "detail": f"模板「{name}」: {err}"}
            # 画布渲染模式（markdown/media/auto，默认 auto；非法拒绝）
            msg_type = str(t.get("msg_type") or "auto")
            if msg_type not in ("markdown", "media", "auto"):
                return {"ok": False, "detail": f"模板「{name}」msg_type 必须为 markdown/media/auto"}
            cleaned.append(
                {
                    "id": tid,
                    "name": name,
                    "blocks": blocks,
                    "for_media": bool(t.get("for_media", False)),
                    "msg_type": msg_type,
                    **({"layout": layout} if layout is not None else {}),
                }
            )
        self.fm.config["templates"] = cleaned
        self.fm.config["template_version"] = 2
        if self._config_obj is not None:
            try:
                self._config_obj.update({"templates": cleaned, "template_version": 2})
                save = getattr(self._config_obj, "save_config", None)
                if save is not None:
                    save()
                # 兜底：save_config 乐观锁/子进程可能静默跳过 → 读回验证，失败原子直写
                cfg_path = getattr(self._config_obj, "config_path", "") or ""
                if cfg_path and os.path.isfile(cfg_path):
                    await asyncio.to_thread(_persist_templates_checked, cfg_path, cleaned)
            except Exception as e:
                logger.warning(f"[dyf] 模板落盘失败: {e!r}")
                return {"ok": False, "detail": f"模板保存失败: {e}"}
        logger.info(f"[dyf] 模板已保存: {len(cleaned)} 个")
        # 不自动重载：builder 动态读 config 即即时生效
        return {"ok": True, "detail": f"已保存 {len(cleaned)} 个模板"}

    async def render(self):
        """积木序列 → 渲染文本（模拟上下文；转发用真实上下文，同一 render_blocks）。"""
        try:
            from astrbot.api.web import request as web_request

            data = await web_request.json(default={}) or {}
        except Exception:
            data = {}
        blocks = data.get("blocks")
        if not isinstance(blocks, list):
            return {"ok": False, "detail": "blocks 必须是列表"}
        for b in blocks:
            err = validate_block(b)
            if err:
                return {"ok": False, "detail": err}
        ctx = {
            "source": "抖音",
            "peer_name": "示例用户",
            "time": "14:32",
            "title": "示例标题",
            "desc": "示例描述",
            "link": "https://example.com/video/1",
            "image_url": "https://example.com/cover.jpg",
        }
        content = self.fm.builder.render_blocks(
            blocks, ctx, markdown=bool(data.get("markdown", True))
        )
        return {"ok": True, "content": content}

    async def draft_get(self):
        """读取消息草稿（blocks 数组 + 画布 layout）。"""
        raw = self.fm.config.get("draft") or ""
        blocks = []
        if raw:
            try:
                blocks = json.loads(raw)
            except Exception:
                blocks = []
        # 画布布局独立键（容错解析，坏 JSON 回 {}）
        layout_raw = self.fm.config.get("draft_layout") or "{}"
        try:
            layout = json.loads(layout_raw)
        except Exception:
            layout = {}
        return {"ok": True, "blocks": blocks, "layout": layout, "draft": raw}

    async def draft_set(self):
        """保存消息草稿（blocks 校验 + 可选 layout 校验后 JSON 序列化存储，不重载）。

        layout is None 不覆盖（保留旧值，兼容前端旧版只发 {blocks}）；
        显式传 layout（含空 {}）才写盘。
        """
        try:
            from astrbot.api.web import request as web_request

            data = await web_request.json(default={}) or {}
        except Exception:
            data = {}
        blocks = data.get("blocks")
        if not isinstance(blocks, list):
            return {"ok": False, "detail": "blocks 必须是列表"}
        for b in blocks:
            err = validate_block(b)
            if err:
                return {"ok": False, "detail": err}
        layout = data.get("layout")
        if layout is not None:
            err = validate_layout(layout, blocks)
            if err:
                return {"ok": False, "detail": err}
        raw = json.dumps(blocks, ensure_ascii=False)
        self.fm.config["draft"] = raw
        if layout is not None:
            self.fm.config["draft_layout"] = json.dumps(layout, ensure_ascii=False)
        if self._config_obj is not None:
            try:
                upd = {"draft": raw}
                if layout is not None:
                    upd["draft_layout"] = json.dumps(layout, ensure_ascii=False)
                self._config_obj.update(upd)
                save = getattr(self._config_obj, "save_config", None)
                if save is not None:
                    save()
            except Exception as e:
                return {"ok": False, "detail": f"草稿保存失败: {e}"}
        return {"ok": True, "detail": "草稿已保存"}

    async def publish(self):
        """发布：blocks → 渲染文本 → 发送到目标（默认 default_target_group）。"""
        try:
            from astrbot.api.web import request as web_request

            data = await web_request.json(default={}) or {}
        except Exception:
            data = {}
        blocks = data.get("blocks")
        if not isinstance(blocks, list):
            return {"ok": False, "detail": "blocks 必须是列表"}
        for b in blocks:
            err = validate_block(b)
            if err:
                return {"ok": False, "detail": err}
        target = str(data.get("target") or self.fm.default_target_group or "")
        if not target:
            return {"ok": False, "detail": "未指定发布目标（target 或 default_target_group 为空）"}
        ctx = {
            "source": "手动",
            "peer_name": "",
            "time": time.strftime("%H:%M"),
            "title": "",
            "desc": "",
            "link": "",
            "image_url": "",
        }
        ctx.update(data.get("context") or {})
        markdown = bool(data.get("markdown", True))
        content = self.fm.builder.render_blocks(blocks, ctx, markdown=markdown)
        if not content.strip():
            return {"ok": False, "detail": "渲染内容为空"}
        ok, err = await self.fm.sender.send_raw_text(target, content)
        return {"ok": ok, "detail": "" if ok else err, "content": content}

    def _schedule_reload(self) -> None:
        """后台自动重载本插件，让配置/深层代码即时生效。"""
        try:
            sm = getattr(self.context, "_star_manager", None)
            if sm is None:
                return
            import asyncio

            asyncio.create_task(self._do_reload(sm))
        except Exception as e:
            logger.warning(f"[dyf] 自动重载失败（可手动点「重载插件」）: {e}")

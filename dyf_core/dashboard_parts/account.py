"""Dashboard API：登录态、账户资料、好友与关注/导入 Cookie 接口。"""
from __future__ import annotations

import asyncio

from astrbot.api import logger


class AccountMixin:
    async def source_groups(self):
        """抖音源群列表（前端来源卡群下拉）；subprocess 模式无该方法则返回空。"""
        fn = getattr(self.gateway, "fetch_groups", None)
        try:
            g = await fn() if callable(fn) else []
        except Exception:
            g = []
        return {"groups": list(g or [])}

    async def login(self):
        self._kick_login()
        return {"ok": True, "detail": "已触发登录"}

    async def submit_mfa(self):
        """接收 Web 配置页提交的短信验证码，喂给登录 MFA 流程。"""
        try:
            from astrbot.api.web import request as web_request

            data = await web_request.json(default={}) or {}
        except Exception:
            data = {}
        code = str((data or {}).get("code") or "").strip()
        if not code:
            return {"ok": False, "detail": "缺少验证码"}
        self.gateway.submit_mfa_code(code)
        return {"ok": True, "detail": "验证码已提交"}

    async def profile(self):
        """账户档案（昵称/头像）：内存/落盘缓存（TTL 300s）内不重拉，超时或缺失才拉取。"""
        gw = self.gateway
        prof = getattr(gw, "_profile", None) or {}
        pts = getattr(gw, "_profile_ts", 0) or 0
        import time
        if not prof:
            # 内存空（如重载后 gateway 重建）→ 读落盘缓存
            prof, pts = gw._load_profile_cache()
            gw._profile = prof
            gw._profile_ts = pts
        if prof and (time.time() - pts) < 300 and prof.get("avatar"):
            return {"profile": prof, "cached": True}
        # 重取条件：头像缺失或已过期（登录成功时 qr 风控可能写入空头像 dict，
        # 若只按"prof 为空"重拉会跳过——真实头像永远不拉取）
        stale = (time.time() - pts) >= 300
        if gw.auth_state.value == "ok" and (not prof or not prof.get("avatar") or stale):
            try:
                from dyf_gateway.douyin.login.alemonjs_py import (
                    DouyinHttpPy,
                    fetch_desktop_self_profile,
                )

                auth = getattr(gw, "_auth", None)
                cookie_str = getattr(auth, "cookie_str", "") or ""
                if cookie_str:
                    dev = getattr(gw, "_device_id", "") or "0"
                    http = DouyinHttpPy(cookie_str)
                    http.set_device({"deviceId": dev})
                    prof = await asyncio.to_thread(fetch_desktop_self_profile, http)
                    gw._profile = prof
                    gw._profile_ts = time.time()
                    gw._store_profile_cache(prof, gw._profile_ts)
            except Exception as e:
                logger.warning(f"[dyf] 拉取账户档案失败: {e}")
        p = getattr(gw, "_profile", None) or prof or {}
        if p:
            return {"profile": p}
        # 未登录/无缓存：回退到登录态基本字段
        uid = getattr(gw, "self_uid", None)
        return {"profile": {"uid": str(uid or ""), "nickname": "", "avatar": ""}}

    async def friends(self):
        """好友列表（familiar-list 全量）：未登录返回空；已缓存（TTL 300s）直接返回，?refresh=1 强制重拉。"""
        gw = self.gateway
        if gw.auth_state.value != "ok":
            return {"friends": [], "detail": "未登录"}
        refresh = False
        try:
            from astrbot.api.web import request as web_request
            q = getattr(web_request, "args", None)
            refresh = bool(q and str(q.get("refresh", "0")) in ("1", "true", "True"))
        except Exception:
            refresh = False
        cached = getattr(gw, "_friends", None) or []
        ts = getattr(gw, "_friends_ts", 0) or 0
        import time
        # 内存缓存为空（如重载后 gateway 重建）→ 读落盘缓存（含时间戳）
        if not cached:
            cached, ts = gw._load_friends_cache()
            gw._friends = cached
            gw._friends_ts = ts
        if cached and not refresh and (time.time() - ts) < 300:
            return {"friends": cached, "cached": True}
        try:
            from dyf_gateway.douyin.login.alemonjs_py import (
                DouyinHttpPy,
                fetch_contact_lists,
                fetch_desktop_self_profile,
            )

            auth = getattr(gw, "_auth", None)
            cookie_str = getattr(auth, "cookie_str", "") or ""
            if not cookie_str:
                return {"friends": [], "detail": "无会话 Cookie"}
            # 诊断：登录态 cookie 键（看有没有 BDTicket/bd_ticket_guard/__ac_nonce）；探针残留，降 debug
            logger.debug(
                "[dyf] COOKIE_KEYS: "
                + ", ".join(
                    sorted(
                        k.split("=")[0].strip()
                        for k in cookie_str.split(";")
                        if "=" in k
                    )
                )
            )
            dev = getattr(gw, "_device_id", "") or "0"
            http = DouyinHttpPy(cookie_str)
            http.set_device({"deviceId": dev})
            # 挂 BDTicket（登录时建证书，ts_sign/private_key/client_cert/server_cert）
            try:
                http.set_bd_ticket(gw._login_flow.session.load_bd_ticket())
            except Exception:
                pass
            # 域隔离（探针 2026-11-12）：following/follower 走 www 登录态（导入的 www cookie，
            # 含 bd-web-sign-page-guard 免私钥材料）；familiar 走主登录(imdesktop) http。
            www_http = None
            try:
                www = gw._login_flow.session.load_www()
            except Exception:
                www = {}
            if (www or {}).get("cookie_str"):
                www_http = DouyinHttpPy(www["cookie_str"])
                www_http.set_device({"deviceId": dev})
                try:
                    www_http.set_bd_ticket(www)
                except Exception:
                    pass
            # following/follower 需要本人真实 uid/sec_uid（uid_tt 是加密值不能当 uid，
            # 用 profile/self 拿真实 uid；profile 失败才 fallback session 持久化的
            # uid/sec_uid，绝不读 uid_tt——否则 www 链路被跳过）
            uid = ""
            sec_uid = ""
            try:
                prof = await asyncio.to_thread(fetch_desktop_self_profile, http)
                uid = prof.get("uid") or ""
                sec_uid = prof.get("sec_uid") or ""
            except Exception as exc:
                logger.warning(f"[dyf] 拉取 self profile 失败(仅 familiar): {exc}")
            # profile 失败或 sec_uid 缺失（风控）：从持久化 session 读 uid/sec_uid，
            # 否则 fetch_contact_lists 的 with_www 条件不满足，following/follower 被跳过
            if not uid or not sec_uid:
                try:
                    sess = gw._login_flow.session.load() or {}
                except Exception:
                    sess = {}
                uid = uid or str(sess.get("uid") or getattr(auth, "uid", None) or "")
                sec_uid = sec_uid or (sess.get("sec_uid") or "")
            friends = await asyncio.to_thread(
                fetch_contact_lists,
                http,
                uid,
                sec_uid,
                bool(www_http),
                www_http,
            )
            gw._friends = friends
            gw._friends_ts = time.time()
            gw._store_friends_cache(friends, gw._friends_ts)
            # 域隔离（探针 2026-11-12）：familiar 走 imdesktop 主登录态；following/follower
            # 走 www 登录态（需 www cookie 导入）。无 www cookie 时 following/follower 缺失提示。
            detail = ""
            fam_err = getattr(http, "familiar_error", "") or ""
            www_err = getattr(www_http, "www_errors", "") if www_http else ""
            if fam_err and www_err:
                detail = f"familiar 拉取失败: {fam_err}; following/follower 拉取失败: {www_err}"
            elif fam_err:
                detail = f"familiar 拉取失败: {fam_err}"
            elif not www_http:
                detail = "following/follower 需 www 登录态——好友页「导入 Cookie」（浏览器 www.douyin.com 登录复制 Cookie 串）"
            elif www_err:
                detail = f"following/follower 拉取失败: {www_err}"
            return {"friends": friends, "detail": detail}
        except Exception as e:
            logger.warning(f"[dyf] 拉取好友列表失败: {e}")
            return {"friends": [], "detail": f"拉取失败: {e}"}

    async def follow(self):
        """回关/取关好友：POST {uid, sec_uid, action=1关注/2取关}。返回 {ok, detail}。"""
        try:
            from astrbot.api.web import request as web_request

            data = await web_request.json(default={}) or {}
        except Exception:
            data = {}
        uid = str((data or {}).get("uid") or "")
        sec_uid = str((data or {}).get("sec_uid") or "")
        action = int((data or {}).get("action") or 1)
        if not uid or not sec_uid:
            return {"ok": False, "detail": "缺少 uid/sec_uid"}
        gw = self.gateway
        if gw.auth_state.value != "ok":
            return {"ok": False, "detail": "未登录"}
        auth = getattr(gw, "_auth", None)
        cookie_str = getattr(auth, "cookie_str", "") or ""
        if not cookie_str:
            return {"ok": False, "detail": "无会话 Cookie"}
        dev = getattr(gw, "_device_id", "") or "0"
        try:
            from dyf_gateway.douyin.follow import follow_user, unfollow_user
            from dyf_gateway.douyin.login.alemonjs_py import DouyinHttpPy

            http = DouyinHttpPy(cookie_str)
            http.set_device({"deviceId": dev})
            try:
                http.set_bd_ticket(gw._login_flow.session.load_bd_ticket())
            except Exception:
                pass
            fn = follow_user if action == 1 else unfollow_user
            return await asyncio.to_thread(fn, http, uid, sec_uid)
        except Exception as e:
            logger.warning(f"[dyf] 关注操作失败: {e}")
            return {"ok": False, "detail": f"关注操作失败: {e}"}

    async def import_cookies(self):
        """手动导入 www 网页登录 Cookie（建 BDTicket）：POST {cookie_str, ts_sign?, private_key?, client_cert?, server_cert?}。"""
        try:
            from astrbot.api.web import request as web_request

            data = await web_request.json(default={}) or {}
        except Exception:
            data = {}
        cookie_str = str((data or {}).get("cookie_str") or "")
        ts_sign = str((data or {}).get("ts_sign") or "")
        private_key = str((data or {}).get("private_key") or "")
        client_cert = str((data or {}).get("client_cert") or "")
        server_cert = str((data or {}).get("server_cert") or "")
        if not cookie_str:
            return {"ok": False, "detail": "缺少 cookie_str（浏览器 www.douyin.com 登录后复制完整 Cookie 串）"}
        try:
            from dyf_gateway.douyin.login.alemonjs_py.bd_ticket import (
                import_www_session,
            )

            res = await asyncio.to_thread(
                import_www_session,
                cookie_str,
                ts_sign,
                private_key,
                client_cert,
                server_cert,
            )
            if res.get("error"):
                return {"ok": False, "detail": res["error"]}
            gw = self.gateway
            await gw.import_login(res["cookie_str"], res)
            return {"ok": True, "detail": "登录态已导入，接收端已用导入会话重启"}
        except Exception as e:
            logger.warning(f"[dyf] 导入登录态失败: {e}")
            return {"ok": False, "detail": f"导入失败: {e}"}

    async def logout(self):
        ok = await self.gateway.logout()
        return {"ok": ok, "detail": "已登出并清除会话" if ok else "当前未登录，无需登出"}

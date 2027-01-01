# PLAN.md — 抖音 → QQ 消息搬运：流程与功能模块规划

> 接手维护基线：`main` @ `a7f4688`（metadata 版本 `1.49.0`，2026-11-23）。
> 本文先固化「端到端流程」与「功能模块边界」，作为后续重构、补测试、排期依据；
> 设计细节仍以 `DESIGN.md` 为准，变更记录以 `CHANGELOG.md` 为准。

## 1. 目标与边界

- **做什么**：个人号登录态接入抖音私信（WebSocket / Protobuf，非官方），把收到的文本、图片、表情、语音、视频卡片、图集按规则搬运到指定 QQ 群（NapCat `aiocqhttp` 或官方 `qq_official` 群聊）。
- **不做什么**：不回抖音私信、不做抖音主动发送、不做 QQ → 抖音反向搬运。
- **质量目标**：不漏（失败落盘重试）· 不重（去重窗口）· 不刷屏（限流 + 分批）· 可排障（日志/记录/告警）· 可配置（Web 控制台热保存）。

## 2. 端到端流程

```mermaid
flowchart LR
    A[抖音账号<br/>扫码/导入登录] -->|session.json| B[WS 收帧<br/>Protobuf 解码]
    B -->|raw MessageBody| C[归一化<br/>msg_type→MessageType<br/>peer/group/昵称]
    C --> D[富化<br/>aweme/detail<br/>desc/封面/图集/直链]
    D --> E{准入判断<br/>自发/来源开关/类型开关<br/>require_peer/关键词}
    E -->|丢弃| X[日志记录丢弃原因]
    E -->|通过| F{去重窗口}
    F -->|重复| X
    F -->|首次| G{限流<br/>全局/按发送者}
    G -->|超限| X
    G -->|放行| H[路由匹配<br/>routes → targets<br/>兜底 default_target_group]
    H -->|无目标| X
    H -->|命中| I{该连接有模板卡?}
    I -->|tgt_cards 命中实体| J[按模板渲染<br/>markdown/media/plain]
    I -->|直连| K[默认构建<br/>头部+正文+卡片图+头图/视频<br/>media 分批]
    J --> L[逐目标投递<br/>context.send_message]
    K --> L
    L -->|成功| M[搬运记录 tracker]
    L -->|失败| N[失败缓存 failed_sends.json]
    N --> O[RetryManager 周期重试<br/>超限丢弃]
    L -->|全部目标失败| P[AlertService 告警 alert_target]
```

### 2.1 阶段清单

| # | 阶段 | 动作要点 | 代码位置 |
|---|------|----------|----------|
| 0 | 登录与会话 | 扫码 / cookie 导入 / 旺旺 MFA 2046；会话写入 `session.json`；失效判定后停止自动重连 | `dyf_gateway/douyin/login/*`、`gateway.py:login/logout/import_login` |
| 1 | 收帧 | `frontier-im` WS 连入，Protobuf 解出 `MessageBody`；线程回调经 `call_soon_threadsafe` 入队；`inprocess`/`subprocess` 两种进程模型同一接口 | `dyf_gateway/douyin/vendored/*`、`worker.py`、`subprocess_gateway.py` |
| 2 | 归一化 | `msg_type` 白名单映射：`7` 文本 / `27` 图片 / `8` 视频卡 / `77,110` 图集分享 / `5` 表情 / `17` 语音 / `50001,50002` 跳过；判定单聊/群聊、对端 `peer_id`、`is_outgoing`、昵称回填 | `converter.py`、`peer.py`、`self_uid.py` |
| 3 | 富化 | 视频卡/图集调 `aweme/detail` 补 `desc`、封面、图集图、`play_url`，回写 `msg.card` / `msg.text` / `msg.media_urls` | `gateway.py:enrich_video/_enrich_video`、`video.py` |
| 4 | 准入判断 | `is_outgoing`、来源 `sources.<p>.enabled`、类型开关 `sources.<p>.types.<t>`（回退 `types_*`）、`require_peer`、`KeywordFilterRule` | `forward_manager.py:handle`、`rules.py` |
| 5 | 去重 | 去重键优先级：视频卡 `video:{itemId}` → `album:{share_item_id}` → 图片 `img:{urls hash}` → `message_id` → 会话聚合 hash；窗口 `dedup_window_seconds` | `forward_manager.py:_dedup_key`、`cache_manager.py:seen` |
| 6 | 限流 | 全局窗口 + 按 `group_id/peer_id` 窗口；滑动 60s；`RateLimiter.prune` 惰性清理 | `ratelimit.py` |
| 7 | 路由匹配 | 路由按序全量匹配（可多命中）：`types` / `senders_include` / `groups_include`；每命中路由产出全部 `targets`；未命中回退 `default_target_group` | `router.py:RouteResolver.resolve`、`forward_manager.py:_resolve_targets` |
| 8 | 连接级模板卡 | `route.tgt_cards[target] → template_cards[id]`（`enabled` 且 `templates` 非空）→ 按模板 `msg_type` 分派 `media`/`markdown`/`plain`；否则直连 `build_chain` | `forward_manager.py:_route_tcard/_template_chains`、`message_builder.py` |
| 9 | 构建与分批 | 渲染积木/占位符 → 头部 + 正文 + 卡片图（视频/图集，Pillow）→ 媒体按 `max_media_per_batch` 分批；正文/卡片只进首批；某批失败即停 | `message_builder.py`、`card.py`、`forward_manager.py:handle` |
| 10 | 投递 | 目标归一化（完整 UMO / `qq:group:gid` / 纯群号）→ `context.send_message`；`qq_official` 仅群聊、可开 markdown；`_in_flight` 防同目标并发 | `message_sender.py`、`forward_manager.py:handle` |
| 11 | 记账/重试/告警 | 每 `(route,target)` 记一条 `tracker` 记录；失败入 `failed_sends.json`；`RetryManager` 周期重试、超 `retry_max_attempts` 丢弃；**全部目标失败**才告警 | `tracker.py`、`retry_manager.py`、`alert.py`、`cache_manager.py` |
| 12 | 控制面 | `/dyf` 命令（status/uid/login/logout/mfa/test）；Web 配置台（拓扑、模板、卡片、好友/群、日志、监控）；`LogRing` 环形日志 | `main.py`、`dashboard.py`、`logs.py`、`web/` + `views/status/` |

## 3. 功能模块划分

按「协议细节隔离在边界内、核心编排与平台无关」分成 8 个模块：

| 模块 | 职责 | 主要文件 | 输入 → 输出 |
|------|------|----------|-------------|
| **M1 登录与会话** | 扫码/导入登录、MFA 二次验证、会话持久化与恢复、登出；`session.json` 是登录与收帧的唯一凭证来源 | `dyf_gateway/douyin/login/{flow,session,mfa,waiter,loader,www_login}.py`、`alemonjs_py/*`、`vendored/login/*` | 配置/cookie/二维码回调 → 会话文件 + 登录事件 |
| **M2 接入网关** | WS 连接/重连/心跳、Protobuf 解码、线程或子进程运行、看门狗、登录态失效判定、事件上报 | `dyf_gateway/base.py`、`__init__.py`、`douyin/{gateway,worker,detector,device}.py`、`vendored/{receiver,proto,auth}.py`、`subprocess_gateway.py` | 抖音帧 → `InboundMessage` 队列 + `GatewayEvent` 流 |
| **M3 归一化与富化** | `msg_type` 白名单映射、单聊/群聊判定、`peer_id`/昵称解析、自身 uid 解析、视频/图集详情补全、好友/群列表拉取 | `converter.py`、`peer.py`、`self_uid.py`、`video.py`、`user.py`、`follow.py`、`group.py` | raw dict → 规范化 `InboundMessage` |
| **M4 策略与路由** | 准入开关、关键词/规则、去重、限流、路由表匹配、模板卡归属解析、搬运明细记录 | `rules.py`、`router.py`、`cache_manager.py`（去重）、`ratelimit.py`、`tracker.py`、`forward_manager.py` 前半 | `InboundMessage` → `[(Route, target)]` 或丢弃原因 |
| **M5 模板与渲染** | 积木模板/占位符、头部/正文/净化/截断、markdown 与媒体链拆分、按钮行解析、信息卡片图渲染 | `message_builder.py`、`card.py`、`model.py`（积木常量/校验） | `InboundMessage` + 模板 + 上下文 → `MessageChain` 列表 |
| **M6 投递与可靠性** | 目标归一化、`send_message` 投递、`qq_official` 限制、markdown 开关、失败缓存、周期重试、告警 | `message_sender.py`、`retry_manager.py`、`alert.py`、`cache_manager.py`（失败缓存） | `MessageChain` + target → 成功/失败 + 重试/告警 |
| **M7 配置、模型与持久化** | 配置 schema 与默认值、配置迁移（模板 v2、`tgt_cards`）、数据目录解析与旧目录迁移、序列化 | `_conf_schema.json`、`dyf_config.py`、`main.py:_resolve_data_dir`、`model.py`、`forward_manager.py:_migrate_templates`、`router.py:_migrate_tgt_cards` | 配置 dict ↔ 运行对象；`data/plugin_data/douyin_dm_mover/` |
| **M8 控制面与可观测** | 插件生命周期装配、`/dyf` 命令、Web API（配置/模板/路由/好友/群/日志/监控）、日志环、前端拓扑与模板编辑器 | `main.py`、`dyf_core/dashboard.py`、`logs.py`、`web/src/**`、`views/status/**` | HTTP/AstrBot 命令 ↔ 运行时对象 |

### 3.1 模块依赖约定（保持单向）

```
M1 登录 ─┐
M2 网关 ─┼─→ dyf_core.model ←─ M4 策略/路由 ─→ M5 渲染 ─→ M6 投递
M3 归一 ─┘                          ↑
M8 控制面 ──────────── 读写 ─── M7 配置/持久化（贯穿各模块）
```

- `dyf_core/` 不感知抖音协议，只认 `InboundMessage` / `MessageGateway` 接口；
- `dyf_gateway/` 只产出模型与事件，不回依赖 `ForwardManager`；
- `vendored/`（含 `vendored/login/`）是唯一耦合 DouYin_Spider 的目录，协议更新只动这里 + `converter.py`。

## 4. 接手体检：与代码不一致处及优先级

> **实施状态（v1.50.0）**：P0–P2 共 10 项已全部落地，详见 `CHANGELOG.md` 的 `1.50.0` 条目；测试位于 `tests/`（pytest），CI 位于 `.github/workflows/ci.yml`。

### P0（先修基线，避免带病迭代）— 已完成 ✅

1. **无自动化测试 / CI**：仓库没有测试目录。建议先对纯逻辑补 pytest：`converter._classify`、`router.matches/resolve/_migrate_tgt_cards`、`forward_manager._dedup_key`、`message_sender.normalize_target`、`message_builder` 渲染与 `validate_block`；用 Fake `context.send_message` 做转发编排回归。
2. **版本号漂移**：`metadata.yaml` 为 `1.49.0`，`main.py` `@register` 仍为 `0.13.0`。统一为单一来源（或至少同步）。
3. **配置 schema 漂移**：`forward_manager` 读取但 `_conf_schema.json` 缺失的键：`dedup_enabled`、`dedup_window_seconds`、`rate_limit_global_enabled/max_per_min`、`rate_limit_sender_enabled/max_per_min`、`keyword_filters`、`require_peer`、`template_cards`、`sources`；`senders_blacklist/senders_whitelist` 只在 README/DESIGN 出现，代码未实现——要么补实现，要么从文档移除。
4. **README / DESIGN 滞后**：README 命令表缺 `login/logout/mfa`，未反映群聊来源、模板/模板卡、Web 控制台、登录后端与 MFA；DESIGN §6.1 配置示例与实际字段差异大。

### P1（核心链路质量）— 已完成 ✅

5. **`ForwardManager.handle` 过长**：准入/去重/限流/路由/渲染/分批/投递/记账/告警混在约 120 行里。建议拆为 pipeline（`Admission` → `Dedupe` → `RateLimit` → `Router` → `Delivery`），返回结构化 `DeliveryReport`，同时可把丢弃原因写进日志/记录方便排障。
6. **重试保真度**：`RetryManager` 重试时重新 `build_chain`，会丢失模板卡替换、卡片图、媒体分批语义；`_attempts` 仅内存态，重启清零。建议缓存待重试的渲染结果或完整投递上下文，并持久化尝试次数。
7. **静默失败**：`CacheManager._save_failed/_load_failed` 的异常被 `pass` 吞掉，落盘失败无感知，至少 `logger.warning`。

### P2（结构治理，择机做）— 已完成 ✅

8. `dashboard.py` 已 1000+ 行（routes/config/templates/draft/profile/friends/groups/logs 全在一起），可按领域拆路由模块，先补 API 测试再拆。
9. CI 加 `ruff check`（配置已有 `ruff.toml`）+ `python -m compileall` + 前端 `npm run build` 产物一致性检查。
10. 依赖版本在 `requirements.txt` 与 `metadata.yaml` 已不一致（`metadata.yaml` 只列 pillow），建议对齐。

## 5. 迭代顺序建议

1. **基线步**：同步版本号、补 schema、更新 README/DESIGN 中已过时部分、建 `tests/` 与最小 CI。
2. **核心回归步**：为流程 §2 的 2/5/7/8/10/11 阶段补单测，把「去重键优先级」「路由多命中」「target 归一化」「模板卡分派」「全失败才告警」固化为断言。
3. **可观测步**：给每条消息一个 trace（message_id / 命中阶段 / 丢弃原因 / 投递结果），日志与 tracker 统一字段。
4. **可靠性步**：重试保真 + 尝试次数持久化；失败缓存落盘异常告警。
5. **结构治理步**：`ForwardManager` pipeline 化、`dashboard.py` 拆分；同步更新 `DESIGN.md`。

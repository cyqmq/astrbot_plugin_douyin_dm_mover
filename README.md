# astrbot_plugin_douyin_dm_mover

把抖音账号收到的私信（文本、图片、表情、语音、视频卡片、图集）按配置路由自动搬运到指定 QQ 群。

AstrBot 插件：以个人号登录态接入抖音私信（Desktop Frontier：pbbp2 二进制帧 + LZ4 + QoS2 游标，非官方），
归一化并补全视频详情后，经路由表投递到 NapCat（`aiocqhttp`）或官方机器人（`qq_official`）群聊。支持单聊与群聊来源、
多类型开关、去重、限流、关键词与发送者黑白名单、失败重试（保留投递配方与尝试次数）、断线补拉、登录态失效告警，
以及内置 Web 配置台（5 页：首页 / 转发规则 / 消息模板 / 记录 / 设置，浅深双主题 + 移动端底部导航）。

## 功能

- **Desktop Frontier 接收通道**：移植 [zhinjs/douyin-im](https://github.com/zhinjs/douyin-im) 的 Desktop 协议（MIT），
  `wss://frontier100-normal.zijieapi.com/ws/v2`（子协议 `pbbp2`）、15s 文本心跳 `hi`、QoS ACK、游标控制帧（frame_type 16/32）
  与 QoS2 游标去重；单帧解码失败不中断连接，断线指数退避重连（1s→30s）。复用现有 `session.json` / `device.json` 登录态。
- **游标持久化与断线补拉**：首次连接用 `cmd=203`（`/v2/message/get_by_user_init`）初始化每会话 checkpoint；
  重连后用 `cmd=301`（`/v1/message/get_by_conversation`）补拉最近 N 个会话的遗漏历史（`cmd=2006` 拉群聊元数据），
  补拉历史通过独立批处理回调交付，**不触发实时路由转发**。
- **单聊 + 群聊来源**：同时识别抖音私聊与群聊消息；群聊按群号路由、可按群成员过滤，单聊按对端好友路由。
- **多类型消息**：文本（`7`）、图片（`27`）、表情（`5`）、语音（`17`）、视频卡片（`8`）、图集分享（`77` / `110`）；
  已读回执等非消息类型（`50001` / `50002`）跳过。
- **视频详情补全**：视频卡/图集可拉 `aweme/detail` 补描述、封面、图集图与去水印播放直链（`video_detail_enabled`）。
- **信息卡片图**：视频/图集转发时渲染 App Store「Today」风格卡片图（封面裁切 + 渐变 + 标题 + 类型），
  无中文字体或渲染失败自动退回文本（`card_enabled`）。
- **模板与连接级模板卡**：内置积木模板（文本/标题/媒体/链接/按钮/分隔线/占位符），按 `msg_type`
  分派 markdown / media / plain 渲染；模板卡是独立实体，可按「路由 → 目标」连接级替换该目标的默认构建。
- **多目标路由**：路由按序匹配、可多命中；每条路由可配置多个 `targets`，不同来源/类型分群。
- **准入与策略**：来源/类型开关、关键词过滤、`require_peer`、发送者黑白名单、去重窗口、全局/按会话限流。
- **失败重试（配方保真）**：发送失败进入持久缓存，重试时按失败时保存的投递配方重建（保留模板卡替换、卡片图、
  媒体分批语义），并持久化尝试次数；超过 `retry_max_attempts` 丢弃。
- **消息收口**：全部目标失败才告警到 `alert_target`，部分成功不误报。
- **媒体分批**：图集按 `max_media_per_batch` 分批发送（正文/卡片图/标题只进首批，某批失败即停后续批次）。
- **登录态告警与登录恢复**：关闭码/关键字/静默看门狗判定登录态失效，告警一次并停止静默重连；
  支持 `/dyf login` 扫码、MFA 二次验证、登出与 Cookie 导入。
- **网关模式**：`inprocess`（默认，线程）或 `subprocess`（独立子进程，崩溃隔离）。
- **Web 配置台**：5 个顶级页面（首页 / 转发规则 / 消息模板 / 记录 / 设置），吸顶顶栏胶囊导航 + 移动端底部固定导航，
  浅色/深色主题；规则用句意化卡片 + 右侧抽屉编辑，模板三栏积木拼装 + 手机预览，记录合并搬运/私信/接收状态/日志（`views/status/`）。

## 安装

在 AstrBot 控制台 → 插件管理 → 从 GitHub 安装，填入仓库地址：

```
https://github.com/cyqmq/astrbot_plugin_douyin_dm_mover
```

或将本仓库 `git clone` 到 AstrBot 的插件目录（如 `data/plugins/`）后重启 AstrBot。

> 需要 AstrBot 版本 `>=4.29.4,<5`（`>=4.29.4` 才提供 `Comp.ActionRow` 跨平台按钮组件）。
>
> 依赖由 `metadata.yaml`（`pip_install`）与 `requirements.txt` 声明并在安装时自动拉取：
> `websocket-client>=1.6.0`、`curl_cffi>=0.7.0`、`ecdsa>=0.18.0`、`cryptography>=42.0.0`、
> `qrcode>=7.4.0`、`Pillow>=10.0.0`。

## 配置

在 AstrBot 插件配置页或内置 Web 配置台填写；`_conf_schema.json` 含全部字段与说明，下表只列常用项。

| 字段 | 说明 |
|------|------|
| `douyin_cookies` | 抖音登录 cookie 字符串，**必须含 `sessionid`**。可扫码登录后自动写回，或手动从浏览器复制 |
| `self_uid` | 本账号数字 uid，用于判定私信对端；留空则自动获取/缓存，或用 `/dyf uid <uid>` 设置 |
| `gateway_mode` | `inprocess`（默认）\| `subprocess` |
| `login_backend` | `alemonjs`（默认，纯 Python 移植）\| `alemonjs_www`（www 扫码产票）\| `douyin_spider`（旧 vendored） |
| `mfa_mode` | `auto_sms`（自动发短信）\| `manual_command`（指令触发发码）\| `alert_wait`（仅告警等 App 验证） |
| `qq_adapter_id` | QQ 适配器实例 id，NapCat 为 `aiocqhttp`，官方 Bot 为 `qq_official` |
| `markdown_enabled` | `qq_official` 通道发送 Markdown 富文本；仅对 `qq_official` 生效，`aiocqhttp` 维持纯文本 |
| `default_target_group` | 路由表未命中时的兜底目标（支持完整 UMO / 简写 / 纯群号） |
| `routes` | 路由表（见下），留空仅用 `default_target_group` |
| `sources` | 来源/类型开关，形如 `{"douyin": {"enabled": true, "types": {"text": true, "emoji": false, ...}}}` |
| `templates` | 推送模板数组：`{id, name, blocks, for_media, msg_type, layout}`（由 Web 配置台编辑，勿手输） |
| `template_cards` | 连接级模板卡实体：`[{id, enabled, templates: [模板名]}]` |
| `alert_target` | 告警目标（登录态失效、全部失败、二维码/登录事件），如 `aiocqhttp:GroupMessage:123456`；留空仅日志 |
| `dedup_enabled` / `dedup_window_seconds` | 去重开关与窗口（默认开、300 秒） |
| `rate_limit_global_enabled` / `rate_limit_global_max_per_min` | 全局每分钟上限（默认开、30） |
| `rate_limit_sender_enabled` / `rate_limit_sender_max_per_min` | 按会话（群/对端）每分钟上限（默认开、10） |
| `keyword_filters` | 命中即丢弃的关键词（逗号分隔，不区分大小写，匹配正文） |
| `require_peer` | `true` 时无法解析对端的消息直接丢弃（默认 `false`） |
| `senders_blacklist` / `senders_whitelist` | 发送者 uid 黑白名单（逗号分隔，匹配 `sender_id` 或 `peer_id`）。黑名单命中丢弃；白名单非空时仅放行名单内 |
| `card_enabled` | 视频/图集是否生成信息卡片图（默认开） |
| `max_media_per_batch` | 媒体分批大小（默认 9，`0` = 不分批） |
| `video_detail_enabled` | 是否补拉视频详情（描述 + 封面，默认开） |
| `retry_enabled` / `retry_interval_seconds` / `retry_max_attempts` | 失败重试开关、间隔（默认 1800 秒）与次数上限（默认 5，超限丢弃） |
| `alert_only_once` | 登录态失效仅告警一次（默认开） |
| `frontier_recover_enabled` | 断线重连后自动补拉遗漏私信（默认开；关闭时仅推进 checkpoint 不拉历史） |
| `frontier_recover_conversations` | 补拉时检查的最近会话数（1-50，默认 50） |
| `frontier_recover_messages` | 每个会话补拉的历史条数（1-50，默认 50） |
| `frontier_http_timeout` | Desktop IM HTTP protobuf 接口（`cmd=203/301/2006`）超时秒数（默认 20） |
| `frontier_cursor_persist` | 持久化 Frontier QoS2 游标与会话 checkpoint（默认开） |
| `frontier_heartbeat_seconds` | Frontier WebSocket 应用层心跳间隔秒数（文本帧 `hi`，默认 15） |
| `log_level` | 运行日志级别（`DEBUG` / `INFO` / `WARNING` / `ERROR`），日志页按此过滤 |

### 路由 `routes`

按序全量匹配（可多命中），每条命中路由产出其全部目标。`targets` 优先，`target` 兼容旧配置。

```json
[
  {
    "name": "视频卡→A群+B群",
    "match": {"types": ["video_card"], "groups_include": ["900001"]},
    "targets": ["qq:group:123456", "aiocqhttp:GroupMessage:654321"],
    "tgt_cards": {"qq:group:123456": "tcard1"}
  },
  {
    "name": "好友文本/图片→B群",
    "match": {"types": ["text", "image"], "senders_include": ["2001"]},
    "target": "aiocqhttp:GroupMessage:654321"
  }
]
```

匹配语义：

- `types`：消息类型白名单，空 = 全部类型。
- 单聊：按 `senders_include` 匹配对端 uid（空 = 全部单聊；只配了 `groups_include` 的路由不接单聊）。
- 群聊：`groups_include` 非空时按 `group_id` 匹配；否则 `senders_include` 非空时按发送者 uid 匹配；两者都空则匹配全部群聊。

目标 `target` 支持三种写法：完整 origin（`aiocqhttp:GroupMessage:群号`）、简写（`qq:group:群号`）、
纯群号（使用 `qq_adapter_id` 拼成群聊 origin）。

`tgt_cards` 是「目标 → 模板卡实体 id」映射，键与 `targets` 中的目标写法一致；缺项或引用无效/未启用/空模板时，
该目标直连默认构建。旧的路由级 `template_card` 仅作为迁移源，首次加载时幂等生成 `template_cards` 实体并写入
`tgt_cards`。

### 模板与模板卡

- `templates`：积木模板列表。模板含 `blocks`（`text` / `heading` / `media` / `link` / `button` / `divider` /
  占位符积木 `source`、`peer_name`、`time`、`title`、`desc`、`link`、`image_url`、`video_url`）、
  `msg_type`（`markdown` / `media` / `auto`）与 `layout`。`for_media=true` 的模板用于语音/文件等媒体链。
- `template_cards`：独立实体 `[{id, enabled, templates: [模板名]}]`。转发时命中 `route.tgt_cards[target]` →
  实体 `enabled` 且模板名非空 → 按模板 `msg_type` 逐模板渲染发送；否则走默认构建（头部 + 正文 + 卡片图 + 媒体分批）。
- 模板编辑器与拓扑连线在 Web 配置台完成，不建议手改 JSON。

## 命令

| 命令 | 说明 |
|------|------|
| `/dyf status` | 查看登录态、self_uid、来源/类型开关、路由数与失败缓存条数 |
| `/dyf uid <数字uid>` | 手动设置并缓存 self_uid（subprocess 模式会同步下发子进程） |
| `/dyf login` | 开始扫码登录，二维码推送到 `alert_target` |
| `/dyf logout` | 登出并清除会话 |
| `/dyf mfa [code]` | 无参 = 触发发送二次验证码（`manual_command` 等模式）；带码 = 提交验证码 |
| `/dyf test [群号]` | 向指定群（缺省用 `default_target_group`）发送测试消息 |

## 登录与会话

- **会话文件**：`session.json`（及 `device_id.json`、`self_uid.json`、`friends_cache.json`、`profile_cache.json`、
  `logs.jsonl`、`failed_sends.json`、`frontier_cursors.json`、`frontier_checkpoints.json`）存于 AstrBot 数据目录
  `data/plugin_data/douyin_dm_mover/`，插件更新/重装不丢登录态与游标/checkpoint。
- **旧目录迁移**：启动时若检测到旧版 `data/dyf/session.json` 或 `device.json` 且新目录不存在同名文件，
  会自动复制到新目录（失败只告警不阻断启动）。
- **登录后端 `login_backend`**：
  - `alemonjs`（默认）：内置 `@alemonjs/douyin` 的纯 Python 移植（`alemonjs_py`），扫码无需 Node.js。
  - `alemonjs_www`：www 扫码产票（`ticket` / `ts_sign` / `client_cert` / `private_key`），IM 仍走 imdesktop。
  - `douyin_spider`：回退到内置 vendored 登录层（`dyf_gateway/douyin/vendored/login/`）。
- **MFA 二次验证（2046）**：`mfa_mode` 为 `auto_sms`（自动发短信）、`manual_command`（`/dyf mfa` 触发发码后
  再提交）、`alert_wait`（仅告警，等用户在抖音 App 完成验证）。验证码也可经 `/dyf mfa <code>` 喂入。
- **登录态失效**：关闭码（默认 `4010,4011,4012`；Frontier 关闭回调携带的 `status_code=` 也会解析）、
  错误关键字（默认 `session,token,unauthorized,auth,login`）或静默看门狗（默认 30 分钟无帧）判定失效后，
  停止自动重连并告警一次；重新 `/dyf login` 或更新 `douyin_cookies` 即可恢复。
- **Web 端登录**：配置台也提供二维码展示/刷新、登录/登出、提交 MFA 与导入 www Cookie（`import_cookies`）。

## Web 配置台

插件注册 `douyin_dm_mover/*` Web API，前端构建产物位于 `views/status/`（入口 `index.html`）。
新版控制台（1.56.0 第二次重写）采用 5 个顶级页面 + 吸顶顶栏（品牌、胶囊导航、接收状态胶囊、主题按钮、头像按钮），
窄屏（≤768px）改为底部固定 5 项导航；支持浅色/深色主题，界面文案均为通俗中文，不展示工程术语。主要能力：

- **首页**：渐变 Hero（登录/未登录两种文案）+ 3 节点「搬运流水线」（抖音账号 → 转发规则 → QQ 目标）+ 失败提示条 + 4 格指标条 + 最近搬运 / 最近发私信的人。
- **转发规则**：子标签「转发规则 / QQ 目标 / 抖音好友 / 抖音群聊」。规则以句意化卡片展示（「当 阿明 发来 视频卡片 → 转发到 NapCat · 群聊 · 123」），右侧抽屉编辑（名称、好友/群聊来源、消息类型、目标与模板卡、规则模板卡序列）；修改自动静默保存；目标改动同步规则引用。
- **消息模板**：三栏（模板列表 / 积木编辑 / 手机预览）；同类卡片可左右并排拼装成一行（拖拽并排或「并排/拆开」），分类积木库含占位符与「信息行」预设；同一行文本在 QQ 拼成一行（空格分隔），同一行按钮合并为一行（每行最多 5 个）；自动校验视频首/末位、按钮置底与必填字段。
- **记录**：子标签「搬运记录 / 最近私信 / 接收状态 / 运行日志」。搬运记录带 全部/成功/失败 计数筛选与搜索、清空；接收状态含状态横幅、4 格指标、断线补拉、接收设置、最近接收日志与「立即补拉」；运行日志按级别筛选、搜索、复制、清空。
- **设置**：账号卡（查看账号 / 重新加载插件 / 退出登录）+ 外观与显示（主题、浮动日志、高级目标卡）+ 分组配置（消息接收 / 转发内容 / 默认目标与发送者过滤 / 限流与过滤 / 运行）+ 底部统一保存条（脏检查）；工程类配置（网关模式、登录后端、MFA 模式、设备 ID、Cookie 等）不在界面展示，但配置键与 schema 保留。
- **账号与登录弹窗**：扫码登录 / 账号与连接；已登录时显示昵称与「已登录」，只有确实在等待短信验证码时才显示验证码输入框。
- **调试浮窗**：`float_log_enabled` 开启后由插件页展示调试日志。

新增 Web API：`GET douyin_dm_mover/receiver`（接收器 + 补拉状态快照）、`POST douyin_dm_mover/recovery`（手动触发补拉）、
`GET douyin_dm_mover/profile`（登录账号昵称）；
`GET douyin_dm_mover/status` 在保留旧字段的同时新增 `receiver`、`receiver_protocol`、`receiver_state`、
`receiver_connected`、`recovery`、`mfa_waiting`、`mfa_mobile`。

## 开发与测试

仓库自带 pytest 测试体系与 GitHub Actions CI：

```bash
pip install pytest ruff
pytest                      # 使用 tests/ 与 pytest.ini（pythonpath=.）
ruff check .                # 静态检查（配置见 ruff.toml）
python -m compileall -q dyf_core dyf_gateway main.py dyf_config.py
cd web && npm ci && npm run build   # 前端构建，输出到 views/status
```

- **测试桩**：`tests/helpers.py` 在导入时把最小 `astrbot.*` 桩（`api` / `event` / `message_components` / `star` /
  `web` / `astrbot_path`）写入 `sys.modules`，并提供 `FakeContext`（记录 `send_message`、可注入失败）、
  `FakeGateway`、`make_msg` / `make_config` 工厂，使测试无需真实 AstrBot 环境即可运行。
- **夹具**：`tests/conftest.py` 提供 `fake_context`、`fake_gateway`、`msg_factory`、`config_factory`。
- **覆盖范围**：转换器分类与元数据透传、路由匹配与模板卡迁移、去重键优先级、目标归一化、模板渲染/校验、转发编排
  （多目标/模板卡/分批/全失败告警/重试配方）、缓存与重试、Frontier 协议（Frame/LZ4/ACK/游标/HTTP 编解码/补拉同步）、
  Dashboard API（`config_get`/`templates_get`/`receiver`/`recovery` 等）。
- **CI**（`.github/workflows/ci.yml`）：`ruff check`、`compileall`、`pytest`，以及 `web/` 的 `npm ci` + `npm run build`。

## 说明与注意

- **接入方式**：接收端已从旧 Web 端点切换为 Desktop Frontier 协议（`dyf_gateway/douyin/frontier.py` +
  `vendored/proto.py` 的 Frame/LZ4/ACK 编解码 + `im_http.py` 的 `cmd=203/301/2006` + `frontier_sync.py` 的 checkpoint/补拉），
  以个人号登录态连接，非官方推送。`vendored/receiver.py` 现仅为 `FrontierReceiver` 的兼容别名（保留旧构造/回调契约）。
  协议变更时优先更新 `frontier.py` / `vendored/proto.py` / `im_http.py` 与 `converter.py`。
- **`qq_official` 限制**：官方机器人仅支持群聊目标，配置与运行时会忽略/跳过私聊 UMO；`markdown_enabled` 仅对
  `qq_official` 生效。
- **subprocess 模式**：独立子进程运行接收端，崩溃/内存泄漏不拖垮 AstrBot；`/dyf uid` 会实时下发到子进程。
- **失败重试**：`failed_sends.json` 记录目标、消息、投递配方（payload）与 `attempts`；旧条目无配方时回退整体
  `build_chain` 重建。缓存损坏或写盘失败会记录 warning，不再静默吞异常。

## 许可

- **插件本体**：MIT License（见 [LICENSE](LICENSE)，Copyright © 2026 contributors）。
- **`vendored/` 例外**：`dyf_gateway/douyin/vendored/` 来自 DouYin_Spider（无开源许可、默认保留所有权利），
  **不在 MIT 许可范围内**，仅限学习与技术研究（详见 LICENSE 例外声明）。
- **zhin-im 移植部分**：`frontier.py`、`frontier_sync.py`、`im_http.py` 以及 `vendored/proto.py` 中的
  Frame/LZ4/ACK/Request/Response 编解码移植自 [zhinjs/douyin-im](https://github.com/zhinjs/douyin-im)
  （MIT License，Copyright (c) 2025-2026 Zhin.js contributors），已在各模块头部保留版权与许可注释。

## 借鉴与致谢
- **Desktop Frontier 协议实现**：移植自 [zhinjs/douyin-im](https://github.com/zhinjs/douyin-im)（MIT License，
  Copyright (c) 2025-2026 Zhin.js contributors）的 `src/services/im/`（frame/lz4/credentials/desktop/transport/
  frontier-cursors/ws-client/inbox 等）——Desktop 身份与 Frontier URL、`__lz4` 帧解压、QoS ACK、游标控制帧与去重、
  push 解析、`cmd=203/301/2006` HTTP protobuf 调用。本插件为 Python 移植并接入既有会话/路由/投递体系。

- **视频信息规范化**：摘取 [z-mio/ParseHub](https://github.com/z-mio/ParseHub) 的
  `parse_video_info`/`remove_video_watermark`（MIT License，Copyright (c) 2024 梓澪）内嵌到
  `dyf_gateway/douyin/video.py`——去水印（playwm→play）、bit_rate 编码过滤（bytevc1）回退、宽高提取；
  增强 `fetch_aweme_detail` 的 play_url/cover 提取。保留上游版权与 MIT 许可（见 `video.py` 模块注释）。
- **信息卡片渲染 / delivery 失败记账 / media 分批 / budget 与 dedupe / feedback 反馈设计**：
  借鉴 [nonebot-plugin-parsehub](https://github.com/ByteColtX/nonebot-plugin-parsehub)
  （MIT License，Copyright (c) 2026 ByteColtX）的**设计思想与概念**——App Store「Today」风格卡片
  （封面裁切聚焦 + 竖直渐变遮罩 + 平台名/标题/类型标签）、发送收口与失败记账、按容量分批、
  共享超时预算与窗口去重、表情/提示反馈。本插件的实现为**独立重写**：`card` 用纯 Pillow（渐变遮罩不用 numpy），
  `delivery/media/dedupe/feedback` 按 AstrBot 上下文重新设计（抖音私信 WS 直收 + AstrBot `send_message` 投递，
  非 ParseHub 链接解析/下载）。未复制 parsehub 源码；其完整 MIT 许可见
  [LICENSE](https://github.com/ByteColtX/nonebot-plugin-parsehub/blob/main/LICENSE)。
- **私信 WebSocket 协议**：复用 [DouYin_Spider](https://github.com/cv-cat/DouYin_Spider) 的私信 WS/Protobuf 协议
  （最小子集内嵌于 `dyf_gateway/douyin/vendored/`），以个人号登录态连接，非官方推送。
  **协议注意**：DouYin_Spider **无开源许可文件**（默认保留所有权利），其 README 声明「仅供学习与技术研究使用」。
  本插件内嵌的子集同样**仅限学习与技术研究**，请勿用于商业分发或任何违法/不良场景；如需商用请先取得
  [cv-cat/DouYin_Spider](https://github.com/cv-cat/DouYin_Spider) 授权。

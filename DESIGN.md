# DESIGN.md — 抖音私信 → QQ 群自动转发插件架构设计

> 插件名：`astrbot_plugin_douyin_dm_mover`（短标识 `douyin_dm_mover`）
> 目标平台：AstrBot（QQ 侧：NapCat / 官方 Bot 均可用）
> 状态：**已实现，维护中；随 1.56.0 同步**

---

## 0. 设计目标与非目标

### 目标
- 抖音账号（个人号，Desktop Frontier：pbbp2 + LZ4 + QoS2 游标，非官方接入）收到的私信（单聊 + 群聊来源），自动转发到指定 QQ 群。
- 不同**来源平台**、不同**消息类型**、不同**会话/发送者**可路由到**不同目标群**，每类消息可独立开关。
- 后续新增平台 / 调整转发规则 / 替换协议实现时，**核心转发逻辑零改动**。
- 登录态失效**主动告警**（不静默重连）；`self_uid` 可配置或自动获取并缓存；协议变更可**局部替换**。
- 可靠性：失败落盘重试（保留投递配方与尝试次数）、去重窗口、限流与媒体分批、全失败才告警；可排障（日志环/记录/告警）。

### 非目标
- 不回抖音私信（只收不答）。
- 不做抖音主动发送、不模拟客户端行为。
- 不做 QQ → 抖音 反向转发。

---

## 1. 已验证的技术事实（源码级）

### 1.1 抖音接入层（1.51.0 起：Desktop Frontier，移植自 `zhinjs/douyin-im`，MIT）

> 旧的 `cv-cat/DouYin_Spider` Web 端点（`wss://frontier-im.douyin.com/ws/v2`，`PushFrame`/`binary,base64,pbbp2`）
> 已下线，仅作为 `vendored/` 历史子集保留（`vendored/receiver.py` 现为 `FrontierReceiver` 的兼容别名导出）。

- **Desktop 身份**：`appId=339757`、`appName=aweme_im_desktop`、`version=1.2.1`、
  `buildNumber=eb11b84dd0eb26ae22321b53426d3f976b920862`、`appKey=e0f82475ab9dbf5717d18b4a9c0d7fd0`、`fpId=89`、
  `biz=douyin_im_pc`、`access=cpp_sdk`、`inboxType=1`、`service=1`、`method=1`；`access_key=md5(fpid+appKey+device_id+salt)`。
- **Frontier WS**：`wss://frontier100-normal.zijieapi.com/ws/v2`，子协议 `pbbp2`，Header 带 `Referer`、
  `Origin: https://imdesktop.douyin.com`、`x-support-qos2: 1`、`x-support-ack: 1`、`Cookie`、`User-Agent`。
- **帧**：`im_proto.Frame`（`seqid/logid` uint64 保留字符串、`service/method/headers/payload_encoding/payload_type/payload/
  log_id_new/server_timing/msg_id/frame_type`）；`payload_encoding="__lz4"` 时按 LZ4 block 解压。
- **QoS**：`need_ack=1 && is_ack!=1` 回 ACK 帧（`is_ack=1, ack_id=log_id_new, ack_code=0`）；15s 文本心跳 `hi`。
- **游标控制帧**：`frame_type=16` 请求游标 → 回 `frame_type=32`（`cursor_file_name`，空游标回 `FILE_NOT_EXIST`）；
  `frame_type=32` 整批校验后合并持久化；`x-msg-qos=2` 帧按 `x-msg-cursor_name/x-msg-cursor_value` 做 QoS2 去重，
  成功交给上层后才 commit。
- **push 解析**：`body` 500（`NewMessageNotify.message` + `ref_msg_info`）/503（`StrangerHasNewMessageNotify`）/
  504（`NewP2PMessageNotify` 扁平消息）；`MessageBody` 字段含 `property_list`(map<string,PropertyItemList>)、
  `reference_info`、`user_profile`、`index_in_conversation_v2`、`index_in_conversation_v1` 等。
- **HTTP protobuf**（`https://imapi3-normal.zijieapi.com`，`desktopImQuery + iid` query，`x-ss-stub=md5(body)`）：
  `cmd=203 /v2/message/get_by_user_init`（会话 + 最近消息）、`cmd=301 /v1/message/get_by_conversation`
  （单会话历史，`direction=1 older`、`anchor_index`、`limit 1..50`，默认过滤 anchor 自身）、
  `cmd=2006 /v1/conversation/list`（群聊元数据）。
- **登录态**：复用 `DouyinAuth` 的 `sessionid`/`cookie_str` 与 `device_id`（`session.json`/`device.json`）；
  `start_blocking()` 为阻塞循环（`websocket-client.run_forever`），断线指数退避 1s→30s。

### 1.2 消息类型映射（`dyf_gateway/douyin/converter.py`）

| `msg_type` | 含义 | 归一化 `MessageType` | 关键字段 / 行为 |
|---|---|---|---|
| `7` | 文本 | `text` | `content["text"]` |
| `8` | 分享视频卡片 | `video_card` | `content["itemId"]`，标题取 `content_title`/`title`/`desc`，封面 `cover_url`/`coverUrl`；`text` 拼标题 + 链接 |
| `27` | 图片 | `image` | `content["resource_url"]["origin_url_list"]`（回退 `url_list`） |
| `77` / `110` | 图集分享 / 新版作品分享 | `image`（`card` 含 `share_item_id`） | 无 `share_item_id` 时落 `other`（dump 待分类，不空转发） |
| `5` | 表情包 | `emoji` | `content["url"]["url_list"][0]` |
| `17` | 语音 | `voice` | `content["resource_url"]["url_list"][0]` |
| `50001` / `50002` | 对方已读 / 消息更新扩展 | 跳过（`None`） | 非独立媒体 |
| 其他 | 未知 | `other` | 有 `content.text` 则带出，否则空 |

会话判定（`peer.py`）：`conversation_type = 2` 为**群聊**（`group_id` = 纯数字 `conversation_id`，
`peer_id` = 发送者 `sender`）；否则为单聊（`peer_id = resolve_peer(conversation_id, self_uid)`，
解析失败时用非自身的 `sender` 兜底）。`is_outgoing = (sender == self_uid)`。
`sender_id` 为发送者 uid，`sender_sec_uid` 为发送者 sec_uid，`peer_name` 按 `content.name/nick_name` →
昵称查询 → `peer_id` 回退。

### 1.3 AstrBot 主动发消息（来源：AstrBot v4 源码）

- `unified_msg_origin = f"{platform_id}:{message_type.value}:{session_id}"`（`MessageSession.from_str` 按 `:` 分三段）
- `platform_id` 是**适配器实例 id**（非固定 `aiocqhttp`/`qq_official`）
- 主动发送：`await context.send_message(origin, chain)`
- 结论：QQ 群 origin = `f"{adapter_instance_id}:GroupMessage:{group_id}"`，可完全脱离事件、按群号推送；
  `qq_official` 仅群聊目标（私聊主动消息受限），`markdown_enabled` 仅对 `qq_official` 生效。

---

## 2. 包结构（当前实际目录）

```
astrbot_plugin_douyin_dm_mover/
├── main.py                      # Star 插件入口：装配、生命周期、/dyf 命令、版本读取
├── metadata.yaml                # 插件元数据（version 为唯一版本来源）
├── requirements.txt             # 运行依赖
├── _conf_schema.json            # 配置 schema（AstrBot 配置页/Web 配置台）
├── dyf_config.py                # 常量与默认值（DEFAULT_DATA_DIR / DEFAULT_SOURCES）
├── dyf_core/                    # ★ 核心：与抖音协议无关
│   ├── model.py                 #   InboundMessage / GatewayEvent / AuthState / MessageType / DeliveryReport / 积木校验
│   ├── listener.py              #   MessageListener：consume_messages / consume_events
│   ├── forward_manager.py       #   ForwardManager：流水线编排（准入/去重/限流/路由/投递/记账/告警）
│   ├── rules.py                 #   BaseRule + MessageTypeRule / KeywordFilterRule / ComposeRule
│   ├── router.py                #   Route / RouteResolver / _migrate_tgt_cards
│   ├── message_builder.py       #   MessageBuilder：build_chain / build_template_chains / render_blocks
│   ├── message_sender.py        #   MessageSender：normalize_target / send / send_raw_text / is_qq_official_group_target
│   ├── cache_manager.py         #   CacheManager：去重窗口 + 失败缓存（原子写盘、attempts/payload）
│   ├── retry_manager.py         #   RetryManager：周期重试（按 payload 配方重建、attempts 持久化）
│   ├── ratelimit.py             #   RateLimiter（全局 + 按会话滑动 60s 窗口）
│   ├── alert.py                 #   AlertService：告警/登录事件推送到 alert_target
│   ├── tracker.py               #   RecentStore：最近发送者与搬运记录（内存态）
│   ├── card.py                  #   render_card_safe：Pillow 信息卡片图渲染
│   ├── dashboard.py             #   DashboardApi façade（导入路径与 Web API 路由不变）
│   ├── dashboard_parts/         #   helpers 纯函数 + Core/Config/Templates/Account/Targets 领域 mixin
│   └── logs.py                  #   LogRing：环形日志（logging.Handler，JSONL 持久化）
├── dyf_gateway/                 # ★ 接入层边界
│   ├── __init__.py              #   build_gateway(config, config_obj) 工厂
│   ├── base.py                  #   MessageGateway 抽象接口
│   ├── subprocess_gateway.py    #   SubprocessGateway（子进程隔离）
│   └── douyin/
│       ├── gateway.py           #   DouyinGateway（inprocess；登录/登出/导入/资料/好友/群/富化）
│       ├── worker.py            #   子进程 worker 入口
│       ├── converter.py         #   原始帧 → InboundMessage（类型白名单映射）
│       ├── peer.py              #   resolve_conv / resolve_peer / is_outgoing
│       ├── self_uid.py          #   SelfIdentityResolver（配置 → 自动获取 → 缓存）
│       ├── device.py            #   device_id 解析与缓存
│       ├── detector.py          #   AuthFailureDetector（关闭码/关键字/静默看门狗）
│       ├── video.py             #   aweme/detail 富化与视频信息规范化
│       ├── user.py / follow.py / group.py   # 资料、好友、群列表
│       ├── frontier.py          #   ★ Desktop Frontier 协议：身份/URL/游标/帧处理/FrontierReceiver/状态视图（移植 zhin-im，MIT）
│       ├── frontier_sync.py     #   ★ FrontierInboxSync：checkpoint 持久化、首次 seed（203）、重连补拉（301，历史批不转发）
│       ├── im_http.py           #   ImHttpClient：Desktop Cookie HTTP protobuf（cmd=203/301/2006）
│       ├── login/               #   登录实现：flow/session/mfa/waiter/loader/www_login/alemonjs_py*
│       └── vendored/            #   兼容子集：proto.py（最小 protobuf + LZ4 + Frame/ACK/Request/Response）、receiver.py（别名导出）
├── web/                         # 前端源码（Vue 3 + Vite + Vue Flow + GridStack）
├── views/status/                # 前端构建产物（index.html + assets/）
└── tests/                       # pytest：helpers 桩 + conftest + 用例
```

**边界原则**：`dyf_core/` 只依赖 `dyf_gateway/base.py` 接口与 `dyf_core/model.py`；`dyf_gateway/` 只产出模型与事件，
不回依赖 `ForwardManager`；`frontier.py` / `im_http.py` / `frontier_sync.py` + `vendored/proto.py` 是协议耦合层。
协议更新只替换该层（+ 必要时 `converter.py`），`dyf_core/` 与 QQ 发送逻辑零改动。

> **已废弃（历史）**：旧设计的 `core/`、`gateway/`、`config.py` 目录/文件已分别演进为 `dyf_core/`、`dyf_gateway/`、
> `dyf_config.py`；`core/listener.py` 保留为 `dyf_core/listener.py`。旧文档中的 `formatter.*`、`dedup.key`、
> `rate_limit.global/per_sender` 嵌套配置已扁平化为 §6.1 的字段。路由级 `template_card` 仅作为迁移源保留，
> 转发链路统一读取连接级 `tgt_cards` + `template_cards`。

---

## 3. 核心数据模型（平台中立）

```python
# dyf_core/model.py
class MessageType(str, Enum):
    TEXT = "text"; IMAGE = "image"; VIDEO_CARD = "video_card"
    EMOJI = "emoji"; VOICE = "voice"; OTHER = "other"

class AuthState(Enum):
    OK = "ok"; EXPIRED = "expired"; UNKNOWN = "unknown"

@dataclass
class InboundMessage:
    source_platform: str      # "douyin"
    message_id: str           # server_message_id
    conversation_id: str      # "0:{type}:{uidA}:{uidB}"（群聊为纯数字会话 id）
    peer_id: str | None       # 单聊=对端 uid；群聊=发送者 uid；None=未能判定
    peer_name: str            # 昵称
    type: MessageType
    text: str                 # 文本；视频卡拼接标题+链接
    media_urls: list[str] = []
    video_url: str = ""       # 视频直链（去水印，详情拉取后填充）
    card: dict | None = None  # 视频/图集卡片 payload（itemId/share_item_id/title/...）
    timestamp: int = 0
    is_outgoing: bool = False # sender==self_uid → True，丢弃
    raw: dict = {}
    conversation_type: int = 1  # 1=单聊 c2c，2=群聊 group
    group_id: str | None = None  # 群聊时=群 ID
    sender_id: str | None = None # 发送者 uid（群聊时=群成员）
    sender_sec_uid: str | None = None  # 发送者 sec_uid

@dataclass
class GatewayEvent:
    kind: str                 # started|message|auth_failure|disconnect|reconnect|error|stopped|qr|mfa|login_started|login_ok|logout
    detail: str = ""
```

`InboundMessage.to_dict()` / `from_dict()` 用于失败缓存序列化（枚举转字符串再还原）。

**`DeliveryReport`**（`ForwardManager.handle` 返回值）：描述一次 `handle` 的处理结果，供日志、测试与上层观察：

| 字段 | 含义 |
|---|---|
| `dropped_reason: str \| None` | 在流水线某阶段被丢弃时的显式原因（`outgoing` / `source_disabled` / `type_disabled` / `peer_unknown` / `keyword_filter` / `sender_blacklist` / `sender_whitelist` / `deduped` / `rate_limited` / `no_route`）；正常投递为 `None` |
| `ok_count` | 成功投递的消息链条数 |
| `fail_count` | 失败投递的消息链条数 |
| `fail_errors` | 失败原因摘要列表（`target: error`） |
| `targets` | 本次命中的目标列表及投递结果 |

---

## 4. Gateway 抽象

```python
# dyf_gateway/base.py
class MessageGateway(ABC):
    @abstractmethod
    async def start(self) -> None: ...                          # 启动 worker（线程/子进程）
    @abstractmethod
    def stream(self) -> AsyncIterator[InboundMessage]: ...      # 归一化消息流
    @abstractmethod
    def events(self) -> AsyncIterator[GatewayEvent]: ...        # 状态/告警事件流
    @abstractmethod
    async def stop(self) -> None: ...
    @property
    def auth_state(self) -> AuthState: ...

    async def set_self_uid(self, uid: int | None) -> None: ...  # 可选，默认 no-op
```

**可选能力**（`DouyinGateway` 与 `SubprocessGateway` 均实现，调用方按需使用）：
`login(timeout)`、`logout()`、`import_login(cookie_str, ticket)`、`trigger_mfa_send()`、`submit_mfa_code(code)`、
`login_in_progress()`、`last_qr_content()`、`set_self_uid(uid)`、`fetch_groups()`、`enrich_video(msg)`、
`receiver_status`（接收器 + 补拉快照）、`trigger_recovery()`（手动补拉），以及 `self_uid` 属性（供 `/dyf status` 与配置台读取）。

### 4.1 两种运行模式（同一接口，可配置切换）

| 模式 | 实现 | 优势 | 场景 |
|---|---|---|---|
| `inprocess`（默认） | 接收端在**独立 daemon 线程**执行；解码后经 `loop.call_soon_threadsafe` 放入 `asyncio.Queue` | 简单、低开销 | 常规使用 |
| `subprocess` | `asyncio.create_subprocess_exec` 拉起 `worker`，逐行 JSON（`{"kind":..., "data":...}`）；父进程用 `StreamReader` 解析；worker 崩溃→退避重启；登录/登出/MFA/self_uid 等经父进程桥接下发 | 进程级硬隔离，崩溃/内存泄漏不拖垮 AstrBot；更新 `vendored/` 重启 worker 即可 | 强隔离 / 协议高风险期 |

> 因为接收端是**阻塞循环**，不能直接跑在 asyncio 事件循环里，故线程/子进程二选一是必须的。

### 4.2 接收通道（Desktop Frontier）与断线补拉

- **接收器**：`FrontierReceiver`（`frontier.py`）保持旧 `DouyinReceiver` 构造/回调契约
  （`on_raw_message(dict)` / `on_status(kind, detail)` / `on_frame()` / `auto_reconnect` 可被外部置 False）。
  单帧解码失败只计数 `decode_errors` 不拖垮连接；`_on_status("close", "status_code=..., msg=...")`
  经正则解析 close code 交给 `AuthFailureDetector`。
- **转换层**：`message_raw()`（`frontier.py`）把规范化消息转成 `converter.py` 消费的 raw dict，透传
  `conversation_type`、`conversation_short_id`、`server_message_id`、消息索引、`ext`、`property_list`、`reference_info`；
  `peer.py` 的 `resolve_conv` 优先使用透传的 `conversation_type`，`converter.py` 的 content 兼容 dict/JSON 字符串/bytes。
- **checkpoint 与补拉**：`FrontierInboxSync`（`frontier_sync.py`）：
  - 首次连接（`needs_seed()`，checkpoints 为空）：`cmd=203` 拉最近会话，写每会话最新 index；
  - 重连成功：`cmd=203` 取最近 `frontier_recover_conversations` 个会话，与 checkpoint 按十进制字符串比较
    （避免 int64 溢出），有更新/新会话则 `cmd=301` 拉最近 `frontier_recover_messages` 条；
  - 补拉历史通过 `on_history_batch(raws, thread)` 独立批回调交付，**不进入实时消息队列、不触发路由转发**；
  - 实时消息到达时 `advance_message(raw)` 推进 checkpoint；网络请求不持锁，锁只在读写 checkpoint/stats 时短暂获取；
  - checkpoint 持久化 `frontier_checkpoints.json`，游标持久化 `frontier_cursors.json`（`frontier_cursor_persist` 控制）。
- **状态快照**：`receiver_status_view()` 合并接收器 + 同步快照，`state` 取值
  `connected` / `connecting` / `disconnected` / `auth_expired` / `idle`；字段含帧/消息/ACK/控制帧/去重/解码错误/重连次数、
  最近开闭/帧时间戳、`close_code/close_reason`、`cursors{file_name,count,persisted}`、
  `sync{seeded,last_seed_ts,last_recover_ts,last_sync_ts,last_error,recover_runs,recover_failures,recovered_messages,
  recovered_threads,recover_batches,last_recovered,in_progress,checkpoints,recover_enabled,recover_conversations,
  recover_messages,persisted}`。subprocess 模式下 worker 以 `{"kind":"status","data":{"kind":"receiver","data":{...}}}`
  上报，stdin `recover` 命令触发手动补拉。

---

## 5. 三个必设计点

### 5.1 登录态失效处理（主动告警，不静默重连）

`AuthFailureDetector`（`dyf_gateway/douyin/detector.py`）检测链：
1. **关闭码/错误判定**（主）：`check_close(code, msg)` / `check_error(e)` 命中配置特征 → `EXPIRED`。
   默认关闭码 `4010/4011/4012`，默认错误关键字 `session,token,unauthorized,auth,login`；
   可配置 `auth_failure_close_codes` + `auth_failure_keywords`（逗号分隔字符串）。
2. **静默看门狗**（辅）：`auth_watchdog_minutes`（默认 30，`<=0` 关闭）内无任何帧 → 发 `error` 事件并主动重连；
   持续无帧则升级 `EXPIRED`（`check_silence(last_frame_ts)`）。
3. **行为差异**：`EXPIRED` 时**禁止自动重连**，避免静默循环；`OK` 时按退避重连。

**告警**：`AlertService` 订阅 `events()`：
- `auth_failure` → `logger` + 推送 `alert_target`（`alert_only_once` 默认 true 防刷屏），并更新 `auth_state` 供 `/dyf status` 查询；
- `qr` → 推送二维码图片（失败退化为链接）；`mfa` → 推送二次验证提示；`login_started` / `login_ok` / `logout` → 推送登录状态；
- `error` → 网关异常告警；
- `notify(text)` 通用业务提示（如全部转发失败）；`alert_target` 为空时仅记录日志。

### 5.2 self_uid 获取（判定对端的关键）

`conversation_id = "0:{type}:{uidA}:{uidB}"`，uid 顺序不固定。**peer = 两个 uid 中 ≠ self_uid 的那个**。

`SelfIdentityResolver` 三级来源（优先级高→低）：
1. 配置显式 `self_uid`；
2. 登录后自动获取（登录结果 `uid`）；
3. `data/plugin_data/douyin_dm_mover/self_uid.json` 缓存（自动获取成功后写盘）。

`resolve_peer(conversation_id, self_uid)`：正则取 `≠ self_uid` 的 uid；两者均等于 self_uid → `None`。
`self_uid` 未解析 → `peer_id=None`；按 `require_peer`（默认 false）决定丢弃（`peer_unknown`）或照常转发。
`is_outgoing = (sender == self_uid)` → 流水线第一阶段丢弃。

### 5.3 协议变更风险（局部替换）

- 协议耦合层为 `frontier.py` / `im_http.py` / `frontier_sync.py` + `vendored/proto.py`（Desktop Frontier，移植自 zhin-im，MIT）；
  `converter.py` 做 Douyin `msg_type` → 自有 `MessageType` 的**白名单映射**，`vendored/receiver.py` 仅为兼容别名导出。
- `gateway_mode="subprocess"` 提供进程级隔离；更新协议层重启 worker 即可。
- `login_backend` 可切换登录实现：`alemonjs`（默认，纯 Python 移植）/ `alemonjs_www`（www 扫码产票）/
  `douyin_spider`（旧 vendored 链路），登录故障可局部回退。
- 依赖策略：**内嵌 `vendored/` 必要子集**，自包含、版本固定；不引整仓 pip 依赖。

---

## 6. 规则与路由（不同来源/类型分群 + 可开关）

### 6.1 配置字段（`_conf_schema.json` 为准的唯一契约）

配置为扁平键（AstrBot 配置页 / Web 配置台读写），核心字段示例（JSON 形态）：

```jsonc
{
  // 登录与接入
  "douyin_cookies": "",                 // 必须含 sessionid
  "self_uid": "",
  "device_id": "",
  "gateway_mode": "inprocess",          // inprocess | subprocess
  "login_backend": "alemonjs",          // alemonjs | alemonjs_www | douyin_spider
  "mfa_mode": "auto_sms",               // auto_sms | manual_command | alert_wait
  "login_timeout": 300,
  "login_mfa_timeout": 300,
  "auth_watchdog_minutes": 30,
  "auth_failure_close_codes": "4010,4011,4012",
  "auth_failure_keywords": "session,token,unauthorized,auth,login",
  "alert_target": "",                   // 管理员 QQ 群/私聊 origin；留空仅日志
  "alert_only_once": true,

  // Desktop Frontier 接收与补拉（1.51.0）
  "frontier_recover_enabled": true,        // 断线重连后自动补拉（关：仅推进 checkpoint）
  "frontier_recover_conversations": 50,    // 补拉检查的最近会话数（1-50）
  "frontier_recover_messages": 50,         // 每会话补拉条数（1-50）
  "frontier_http_timeout": 20,             // IM HTTP 超时秒数（cmd=203/301/2006）
  "frontier_cursor_persist": true,         // 持久化游标 + checkpoint
  "frontier_heartbeat_seconds": 15,        // WS 应用层心跳间隔（文本帧 hi）

  // 来源与类型开关
  "sources": {
    "douyin": {
      "enabled": true,
      "types": {"text": true, "image": true, "video_card": true, "emoji": false, "voice": false, "other": true}
    }
  },

  // 路由（按序全量匹配，可多命中）
  "routes": [
    {
      "name": "视频卡→A群+B群",
      "match": {"types": ["video_card"], "groups_include": ["900001"]},
      "targets": ["qq:group:123456", "aiocqhttp:GroupMessage:654321"],
      "tgt_cards": {"qq:group:123456": "tcard1"}   // 目标→模板卡实体 id；缺项=该目标直连
    },
    {
      "name": "好友文本/图片→B群",
      "match": {"types": ["text", "image"], "senders_include": ["2001"]},
      "target": "aiocqhttp:GroupMessage:654321"       // 兼容单选；targets 优先
    }
  ],
  "default_target_group": "",           // 路由未命中时的兜底（支持 UMO / 简写 / 纯群号）
  "template_cards": [                   // 连接级模板卡实体
    {"id": "tcard1", "enabled": true, "templates": ["模板A", "模板B"]}
  ],

  // 准入策略
  "require_peer": false,
  "keyword_filters": "",                // 逗号分隔关键词，命中正文即丢弃
  "senders_blacklist": "",              // 逗号分隔 uid；命中 sender_id 或 peer_id 即丢弃
  "senders_whitelist": "",              // 逗号分隔 uid；非空时仅放行名单内
  "dedup_enabled": true,
  "dedup_window_seconds": 300,
  "rate_limit_global_enabled": true,
  "rate_limit_global_max_per_min": 30,
  "rate_limit_sender_enabled": true,
  "rate_limit_sender_max_per_min": 10,

  // 构建与投递
  "qq_adapter_id": "aiocqhttp",
  "markdown_enabled": true,             // 仅对 qq_official 生效
  "max_message_length": 1000,
  "include_link": true,
  "sanitize_body": true,
  "card_enabled": true,
  "max_media_per_batch": 9,             // 0=不分批
  "video_detail_enabled": true,
  "templates": [],                      // {id,name,blocks,for_media,msg_type,layout}
  "template_version": 2,
  "header_template": "[转发] {source} {peer_name} · {time}",  // legacy：迁移至 templates[0]

  // 重试与观测
  "retry_enabled": true,
  "retry_interval_seconds": 1800,
  "retry_max_attempts": 5,
  "log_level": "INFO",
  "float_log_enabled": false,
  "draft": ""
}
```

> `sources` 缺省时 `main.py` 使用 `DEFAULT_SOURCES`；类型开关在无 `sources` 配置时回退到顶层 `types_<type>` 键。
> 模板结构 `template_version=0/1` 时由 `ForwardManager._migrate_templates` 迁移到 v2（`content` → `text` 积木）。

### 6.2 规则接口

```python
# dyf_core/rules.py
class BaseRule(ABC):
    def evaluate(self, msg: InboundMessage) -> bool: ...   # False = 丢弃

class MessageTypeRule(BaseRule): ...      # 类型开关
class KeywordFilterRule(BaseRule): ...    # 正文命中关键词 → False（不区分大小写，空列表不过滤）
class ComposeRule(BaseRule): ...          # AND 组合
```

### 6.3 路由匹配语义（`RouteResolver.resolve` / `Route.matches`）

- 路由先按 `types` 过滤（空 = 全部类型）。
- **单聊**（`conversation_type != 2`）：按 `peer_id` 匹配 `senders_include`（为空 = 全部单聊）；
  只配了 `groups_include` 的路由不匹配单聊。
- **群聊**（`conversation_type == 2`）：`groups_include` 非空时按 `group_id` 匹配；否则 `senders_include`
  非空时按发送者（`peer_id`）匹配；`groups_include` 与 `senders_include` 都空 → 匹配全部群聊。
- 按序全量匹配（可多命中）：每条命中路由产出其全部 `targets`（`targets` 优先，回退 `target`）；未命中回退
  `default_target_group`（无路由上下文，无模板卡替换）；仍无目标 → `no_route` 丢弃。
- `tgt_cards`：`{目标字符串: 模板卡实体 id}`，值不在 `template_cards` 中则忽略该映射（该目标直连）。
  旧路由级 `template_card` 由 `_migrate_tgt_cards` 幂等迁移为实体并写入全部目标的 `tgt_cards`。

### 6.4 ForwardManager 流水线与 DeliveryReport

`ForwardManager.handle(msg) -> DeliveryReport` 按以下顺序执行，任一阶段丢弃都返回带 `dropped_reason` 的报告，
不再静默 `return`：

1. **准入判定**：`outgoing`（自发）→ `source_disabled`（`sources.<platform>.enabled=false`）→
   `type_disabled`（类型开关关闭）→ `peer_unknown`（`require_peer=true` 且 `peer_id=None`）→
   `keyword_filter`（正文命中关键词）→ `sender_blacklist`（`sender_id` 或 `peer_id` 在黑名单）→
   `sender_whitelist`（白名单非空且 `sender_id`/`peer_id` 均不在名单）。
2. **去重**：`dedup_enabled` 时以去重键查窗口，命中 → `deduped`（去重通过后才记录发送者，避免同一作品两帧重复计入明细）。
3. **限流**：全局窗口 + 按会话（`group_id or peer_id`）窗口，超限 → `rate_limited`。
4. **路由**：解析 `[(route, target)]`，空 → `no_route`。
5. **构建/投递**：渲染卡片图（`card_enabled` 且为视频卡/图集，`asyncio.to_thread`）；逐目标：
   - `qq_official` 私聊目标跳过（告警日志）；
   - `_in_flight` 防同目标并发；
   - 命中连接级模板卡（`route.tgt_cards[target]` → 实体 `enabled` 且模板非空）→ 按模板逐条渲染发送；
   - 否则按 `max_media_per_batch` 分批构建 `build_chain(msg, card_image if is_first else None, media_slice, with_text=is_first)`：
     正文/卡片图/标题只进首批；某条链发送失败即 `break` 停止该目标后续批次；
   - 每目标记一条 `tracker` 搬运记录（合并分批结果）。
6. **记账/重试/告警**：失败链入 `failed_sends.json`（含投递配方 payload）；全部目标全部链失败（`ok_count == 0 and fail_count`）
   才 `alert.notify` 告警；部分成功仅 info 日志。

**限流**（`ratelimit.py`）：滑动 60s 窗口；全局 + 按 `group_id/peer_id`；发送者窗口超过 100 个且距上次清理 >60s 时
惰性回收静默窗口，防内存增长。

**去重键优先级**（`forward_manager._dedup_key`）：
1. 视频卡：`video:{itemId}`（`card.itemId` / `item_id`；同作品两帧去重）；
2. 图集：`album:{share_item_id}`（`card.share_item_id`）；
3. 图片：`img:{urls hash}`（`media_urls` 排序后 md5）；
4. `message_id`（`server_message_id`）；
5. 会话聚合 hash：`md5(source_platform:conv:type:text)`，群聊 `conv=group_id`、单聊 `conv=peer_id`。

### 6.5 失败重试：投递配方与尝试次数

- **失败缓存** `data/plugin_data/douyin_dm_mover/failed_sends.json`：条目 `{target, msg, ts, attempts, payload}`；
  列表上限 500 条；`_save_failed` 采用 `tmp + os.replace` **原子写盘**，失败/损坏记录 `logger.warning`（不再静默吞异常）。
- **投递配方 payload**（失败时由转发编排按实际发送内容生成，重试端按配方重建，保留模板卡替换、卡片图重渲染与媒体分批语义）：

```json
{
  "version": 1,
  "items": [
    {
      "kind": "template",
      "tpl": {"id": "t1", "name": "模板A", "blocks": [{"type": "text", "data": {"text": "{title}"}}], "msg_type": "markdown"},
      "skip": 0
    },
    {
      "kind": "default",
      "card_image": true,
      "media": ["https://.../a.jpg", "https://.../b.jpg"],
      "with_text": true,
      "skip": 0
    }
  ]
}
```

  - `kind="template"`：`tpl` 为模板快照（`build_template_chains` 渲染）；`kind="default"`：`card_image`（是否重渲染卡片图）、
    `media`（该批媒体 URL 列表）、`with_text`（是否带头部+正文，仅首批为 true）。
  - `skip`：该条目内已成功发送的链条数偏移，重试从下一条未成功的链开始（已成功的链不重发）。
  - 旧条目无 `payload`（`None`）时回退 `build_chain(msg)` 整体重建。
- **attempts 持久化**：每条失败缓存带 `attempts`，每次重试失败由 `CacheManager.increment_attempts` 递增并落盘；
  `RetryManager` 达到 `retry_max_attempts` 时移除条目并告警日志（`重试超限丢弃`）。重启后尝试次数不清零。
- `RetryManager.run()` 按 `retry_interval_seconds`（最小 60 秒）循环调用 `retry_failed()`；`retry_enabled=false` 不启动。

---

## 7. MessageSender（QQ 群主动推送）

```python
# dyf_core/message_sender.py
class MessageSender:
    def build_origin(self, group_id: str) -> str:
        return f"{self.qq_adapter_id}:GroupMessage:{group_id}"

    def normalize_target(self, target: str) -> tuple[str, str | None]: ...
    async def send(self, target: str, chain: MessageChain) -> tuple[bool, str]: ...
    async def send_raw_text(self, target: str, text: str) -> tuple[bool, str]: ...
```

**`normalize_target` 三种写法**：
1. 完整 origin：`aiocqhttp:GroupMessage:123456` → 原样；
2. 简写：`qq:group:123456` → `f"{qq_adapter_id}:GroupMessage:123456"`；
3. 纯群号：`123456` → `f"{qq_adapter_id}:GroupMessage:123456"`；
   其他形态原样作为 origin。

**markdown 行为**：`origin` 以 `qq_official:` 开头且 `markdown_enabled=true` 时调用 `chain.use_markdown(True)`
（官方 adapter 将 plain_text 作为 Markdown 载荷 `msg_type=2` 发送；带媒体链时 adapter 自动构造 `msg_type=7` 并 pop markdown）；
`aiocqhttp` 不受影响，维持纯文本。`is_qq_official_group_target(target)`：`qq_official` 且第二段不是
`GroupMessage` 时返回 False（配置加载时 `default_target_group` / `alert_target` 会被置空并告警，运行时跳过该目标）。

**输出兼容处理**：
- 模板/头部 + 正文：`render_blocks` 渲染积木，`_sanitize` 净化（`**`/`` ` ``/`~~`/`*`，`sanitize_body` 控制），
  `max_message_length` 截断；
- 用户模板（含视频积木）拆为视频链 + Markdown 链；长链接/按钮独立 Markdown 链（富媒体链会 pop keyboard）；
- 多目标：逐目标发送，单目标失败不影响其他目标；`send` 捕获异常返回 `(False, err)`（`str(e)` 为空时退回异常类型名）。

---

## 8. 插件装配与生命周期（`main.py`）

```python
@register("astrbot_plugin_douyin_dm_mover", "cyqmq", "...", _PLUGIN_VERSION, repo)
class DouyinForwardPlugin(Star):
    def __init__(self, context, config):
        # 清理自身模块缓存（重载兜底）→ _resolve_data_dir() → build_gateway
        # → ForwardManager → MessageListener → LogRing → DashboardApi.register()
    async def initialize(self):
        self.logring.attach()
        await self.gateway.start()
        self._tasks = [
            asyncio.create_task(self.listener.consume_messages()),
            asyncio.create_task(self.listener.consume_events()),
            asyncio.create_task(self.forward_manager.retry.run()),
        ]
    async def terminate(self):
        # 取消全部 task → logring.detach() → gateway.stop()
```

- **版本号单一来源**：`_PLUGIN_VERSION` 从 `metadata.yaml` 的 `version:` 读取（读取失败回退 `0.0.0` 并告警），
  `@register` 使用该值，避免手写漂移。
- **数据目录**：`_resolve_data_dir()` 锚定 `get_astrbot_data_path()/plugin_data/douyin_dm_mover`（取不到时回退
  相对 `data/plugin_data/douyin_dm_mover` 的绝对路径）；若旧版 `data/dyf/{session.json,device.json}` 存在且新目录缺同名文件，
  启动时复制迁移（失败仅告警）。
- **命令**：`/dyf status | uid <uid> | login | logout | mfa [code] | test [群号]`（见 §14）。
- **持久化只写数据目录**（session/device/self_uid/friends/profile 缓存、`failed_sends.json`、`logs.jsonl`、
  `frontier_cursors.json`、`frontier_checkpoints.json`），不写插件目录。
- **重载**：`_purge_own_modules` 清理 `dyf_gateway`/`dyf_core`/`dyf_config` 与插件主模块缓存；Web `reload` 走
  `star_manager.reload("astrbot_plugin_douyin_dm_mover")`（30s 超时）。

---

## 9. 已确认的设计决策

| # | 决策 | 结论 |
|---|---|---|
| D1 | 网关模式 | 默认 `inprocess`（线程）；`subprocess` 作为可选硬隔离，同一接口 |
| D2 | 路由匹配 | 按序全量匹配、支持多命中；每条路由产出全部 `targets`；未命中回退 `default_target_group` |
| D3 | 视频卡片输出 | 文本摘要 + 视频链接（标题 + `douyin.com/video/{itemId}`），可选卡片图与详情补全 |
| D4 | 依赖策略 | 内嵌 `vendored/` 子集，不引整仓 pip 依赖；依赖由 `metadata.yaml` / `requirements.txt` 声明 |
| D5 | 模板卡 | 独立实体 `template_cards` + 连接级映射 `route.tgt_cards`；旧 `route.template_card` 仅迁移源 |
| D6 | 文本与媒体 | 均通过 `context.send_message(origin, chain)` 投递；`qq_official` 仅群聊、可开 markdown |
| D7 | 可靠性 | 失败缓存保存投递配方与 attempts；全失败才告警；缓存原子写盘并记录异常 |

---

## 10. 风险与合规说明

- **非官方接入风险**：个人号 + WebSocket/Protobuf 接收私信属非官方方案，存在抖音风控/封号风险。代码做好异常捕获与日志，网关异常不拖垮 AstrBot。
- **协议漂移**：抖音可能变更 protobuf/端点，由 `vendored/` + `converter.py` 局部消化；`gateway_mode="subprocess"` 可降低影响面。
- **QQ 侧**：依赖 AstrBot 已部署的 NapCat/官方 Bot，`unified_msg_origin` 构造需匹配实际适配器实例 id；`qq_official` 私聊目标被忽略/跳过。
- **登录后端差异**：`alemonjs` 默认 imdesktop 扫码不产票，需票据/风控场景可切 `alemonjs_www` 或 `douyin_spider`。

---

## 11. 实现顺序（已完成，保留作历史）

1. `dyf_core/model.py` + `dyf_gateway/base.py`（抽象先行）
2. `dyf_gateway/douyin/vendored/` 子集 + `converter.py` + `detector.py` + `self_uid.py` + `peer.py`
3. `dyf_core/rules.py`、`router.py`、`ratelimit.py`、`cache_manager.py`
4. `dyf_core/message_builder.py`、`message_sender.py`（含 origin 解析、截断、净化）
5. `dyf_core/forward_manager.py`、`retry_manager.py`、`alert.py`
6. `dyf_config.py` + `main.py` 装配 + `/dyf` 命令
7. 1.50.0：`forward_manager` 流水线化、重试配方保真、`dashboard_parts` 拆分、测试与 CI

---

## 12. 参考实现映射（已分析源码）

| 参考插件 | 吸收的模式 | 落到本实现 |
|---|---|---|
| `astrbot_plugin_turnrig` | Listener / ForwardManager / MessageBuilder / MessageSender 职责切分；去重与 `in_flight`；限流窗口；自我消息过滤；失败缓存+周期重试 | `dyf_core/listener.py`、`forward_manager.py`、`message_builder.py`、`message_sender.py`、`cache_manager.py`、`retry_manager.py` |
| `astrbot_plugin_discord_qq_bridge` | 最小发送链路 `context.send_message(f"aiocqhttp:GroupMessage:{gid}", MessageChain)`；多目标循环；长度截断；markdown 净化 | `dyf_core/message_sender.py`、`message_builder.py` 净化与截断 |
| `astrbot_sowing_discord` | 抽象 `BaseRule.evaluate()->bool` 基类 + 具体规则独立封装；缓存与规则评估分离 | `dyf_core/rules.py`、`cache_manager.py` + 数据目录 |
| `nonebot-plugin-parsehub` / `z-mio/ParseHub` | 信息卡片渲染、失败记账、媒体分批、视频信息规范化（见 README 致谢） | `dyf_core/card.py`、`message_builder.py`、`dyf_gateway/douyin/video.py` |

---

## 13. 登录健壮化（现状）

### 13.1 目标与现状
- 不依赖手动复制 cookie：`/dyf login` 或配置台扫码（QR 推送到 `alert_target`）产出会话，自动持久化。
- 会话持久化：`data/plugin_data/douyin_dm_mover/session.json`（cookie/ticket/ts_sign/client_cert/private_key/dtrait_blob/uid/device_id 等）；
  旧版 `data/dyf/` 启动迁移（见 §8）。
- 登录与私信接收共享同一份 cookie：登录成功 → `session.save(auth, backend=...)` → 同步写回配置（`douyin_cookies`/`self_uid`/`device_id`）→
  重启接收端；接收端 `start()` 优先会话（`_apply_session_or_config`）。
- 2046 二次验证独立支路，登录失败不静默重连。

### 13.2 登录后端（`login_backend`）
- `alemonjs`（默认）：`dyf_gateway/douyin/login/alemonjs_py/` 为 `@alemonjs/douyin` 的纯 Python 移植，`alemonjs_py_login.py`
  驱动 `qrcode_login_async`，无需 Node.js，可带回设备与 profile。
- `alemonjs_www`：`www_login.www_qrcode_login_async`（www 扫码，响应头产票 `bd-ticket-guard-server-data` 等），IM 仍走 imdesktop。
- `douyin_spider`：旧 `login/flow.py`（`loader.py` 注入的 vendored `login_api.py`），保留 `vendored/login/` 协议实现。
- `mfa_mode`（`login/mfa.py` + `login/waiter.py`）：

| 模式 | 行为 |
|---|---|
| `auto_sms`（默认） | 自动发码，验证码由 `CodeWaiter.code_source` 获取（默认等待，QQ 下经 `/dyf mfa <code>` 喂入） |
| `manual_command` | 不自动发码，`/dyf mfa`（无参）触发发码后再取码 |
| `alert_wait` | 仅告警，等待用户在抖音 App 完成验证（不发短信） |

### 13.3 Gateway 登录接口（inprocess 与 subprocess 同接口）
`login(timeout)`、`logout()`、`import_login(cookie_str, ticket)`、`trigger_mfa_send()`、`submit_mfa_code(code)`、
`login_in_progress()`、`last_qr_content()`、`set_self_uid(uid)`、`fetch_groups()`。
`login(timeout)` 发出 `login_started` → `qr` → 成功 `login_ok` / 失败 `error`；`logout` 发 `logout` 并清除会话文件。

### 13.4 命令
- `/dyf login`：扫码登录（二维码推送 `alert_target`），成功保存会话并重启接收端。
- `/dyf logout`：登出并清除会话。
- `/dyf mfa [code]`：无参 = 触发发码；带码 = 提交验证码。
- `/dyf status` / `/dyf uid <uid>` / `/dyf test [群号]`。

### 13.5 文件
`dyf_gateway/douyin/login/{flow,session,mfa,waiter,loader,www_login,alemonjs_py_login}.py`、`alemonjs_py/*`、
`dyf_gateway/douyin/vendored/login/*`；`AlertService` 处理 `auth_failure/error/qr/mfa/login_started/login_ok/logout` 事件。

---

## 14. 控制面与可观测（1.50.0）

### 14.1 `/dyf` 命令（`main.py`）
| 命令 | 行为 |
|---|---|
| `/dyf status` | 登录态、`self_uid`、抖音来源开关/类型开关、路由数、失败缓存条数 |
| `/dyf uid <uid>` | 校验数字 → `gateway.set_self_uid(v)`（缓存 + subprocess 下发） |
| `/dyf login` | 后台任务 `gateway.login(login_timeout)`，立即返回提示 |
| `/dyf logout` | `gateway.logout()` |
| `/dyf mfa [code]` | 有码 `submit_mfa_code`；无码 `trigger_mfa_send` |
| `/dyf test [群号]` | `sender.send_raw_text(t, "dyf 测试消息")`，缺省目标取 `default_target_group` |

### 14.2 DashboardApi（Web API）
`dashboard.py` 为 façade，保留 `from dyf_core.dashboard import DashboardApi` 导入路径与全部 `douyin_dm_mover/*` 路由；
内部拆为 `dyf_core/dashboard_parts/`：`helpers.py`（纯函数：`_targets_of`、`_route_diff`、`_qr_data_url`、
`_bad_placeholders`、`validate_layout`、`_persist_templates_checked` 等）+ `Core` / `Config` / `Templates` /
`Account` / `Targets` 领域 mixin。已注册路由分组：

| 领域 | 路由（`douyin_dm_mover/` 前缀） | 说明 |
|---|---|---|
| Core（`core.py`） | `register()` + `status`(GET)、`receiver`(GET)、`recovery`(POST)、`senders`(GET)、`records`(GET)、`records/clear`(POST)、`qrcode`(GET)、`qrcode/refresh`(POST)、`logs`(GET)、`logs/clear`(POST)、`reload`(POST) | 路由注册、运行状态（含 `receiver`/`receiver_protocol`/`receiver_state`/`receiver_connected`/`recovery`）、接收器状态快照、手动补拉、二维码、搬运记录、日志、重载 |
| Config（`config.py`） | `config/get`(GET)、`config/set`(POST) | 读取配置+schema、保存配置（路由 diff 日志、热更新、迁移） |
| Templates（`templates.py`） | `templates/get`(GET)、`templates/set`(POST)、`render`(POST)、`messages/draft`(GET/POST)、`messages/publish`(POST) | 模板读写校验、同源渲染预览、草稿与发布 |
| Account（`account.py`） | `login`(POST)、`logout`(POST)、`mfa`(POST)、`profile`(GET)、`friends`(GET)、`follow`(POST)、`import_cookies`(POST)、`source_groups`(GET) | 登录生命周期、MFA、账户资料、好友列表/回关、导入 www Cookie、抖音源群列表 |
| Targets（`targets.py`） | `groups`(GET)、`platforms`(GET)、`umos`(GET) | QQ 可发送群列表、平台实例、已记录 UMO |

### 14.3 可观测组件
- **`LogRing`**（`dyf_core/logs.py`）：挂载到 `astrbot.api.logger` 的 `logging.Handler`，捕获含 `[dyf]` 的日志，
  保留最近 200 条（`deque`），按 `log_level` 过滤，JSONL 持久化到数据目录 `logs.jsonl`（>2MB 重写为最近条目），
  重载后恢复；`attach()`/`detach()` 随 `initialize`/`terminate` 启停。
- **`RecentStore`**（`tracker.py`）：内存态最近发送者（60 条）与搬运记录（120 条，每目标一条），重启清空，仅供 Web 视图。
- **`AlertService`**（`alert.py`）：`alert_target` 推送登录事件/二维码/MFA、登录态失效（`alert_only_once`）与全失败告警。
- **Web 构建产物**：`web/`（Vue 3 + Vite；1.55.0 起不再使用 Vue Flow / GridStack）`npm run build` 输出到 `views/status/`
  （`index.html`、`assets/`）。

### 14.4 前端控制台（1.56.0 第二次重写：5 页信息架构）

- **设计令牌**：`style.css` 定义浅/深色两套 CSS 变量（`--bg/--surface/--surface-2/--surface-3/--text/--text-2/--text-3/--border/--border-strong/--ok/--bad/--warn/--accent/--accent-soft/--qq/--qq-soft/--ink/--ink-fg`），
  墨色主按钮 + 抖音红/QQ 蓝点缀，圆角 20px、软阴影；主题由 `html[data-theme]` 切换并持久化 `localStorage.dyf_theme`。
- **外壳**：`.shell` 吸顶 `.topbar`（品牌 `.brand` + 5 个胶囊 `.nav-btn`（`NAV`：首页 / 转发规则 / 消息模板 / 记录 / 设置）+
  右侧 `.live-pill` 接收状态胶囊（点击跳到记录-接收状态）、主题按钮、`.avatar-btn` 账号按钮）+ `.page` 主体；
  ≤768px 顶栏导航隐藏，改为底部固定 `.bottom-nav`（5 项，`short` 文案）。断点：1120 / 960 / 768 / 520。
- **页面**（`components/tabs/`，每个顶级页面是一个组件，子页面用 `.subtabs` + store 里的 `rulesTab`/`recordsTab`/`recordsFilter`）：
  - `HomeTab`：渐变 Hero（已登录/未登录两套文案与动作）+ 3 节点「搬运流水线」`.pipeline`（抖音账号 → 转发规则 → QQ 目标，CSS 流动点）+
    失败提示条 + 4 格 `.stat-row` + 最近搬运 / 最近发私信的人。
  - `RulesTab`：子标签「转发规则 / QQ 目标 / 抖音好友 / 抖音群聊」。规则列表为句意化 `.rule-card`，编辑在右侧 `.drawer`
    （名称、谁的私信、限定群聊、消息类型、目标+模板卡、规则模板卡序列）；保留 `scheduleLiveSave()` 自动保存、目标卡 `updateTarget/deleteTarget/routesUsing`
    同步规则引用、删除规则重映射 `templateCards.routeIndex`；好友支持回关与导入网页登录状态，群聊可展开成员。
  - `TemplatesTab`：三栏 `.tpl-layout`（`.tpl-side` 模板列表 / `.tpl-editor` 积木编辑 / `.preview-col` 手机预览）；类型切换为彩色 `.kind-select`，
    同类卡片同行/拆开、拖拽并排、校验、600ms 防抖保存；元数据与校验在 `components/cards/kindInfo.js`，预览渲染在 `components/cards/renderBlocks.js`
    （1.52.0 线性积木编辑、1.53.0 按钮同行、1.54.0 卡片左右并排 + 后端 `_merge_inline_rows` 延续）。
  - `RecordsTab`：子标签「搬运记录 / 最近私信 / 接收状态 / 运行日志」。搬运记录带 全部/成功/失败 计数 `.seg` 筛选与搜索、清空；
    接收状态含 `.receiver-banner`（立即补拉）、4 格指标、断线补拉、接收设置、最近接收日志；运行日志带级别筛选、搜索、复制、清空。
  - `SettingsTab`：账号卡（查看账号 / 重新加载插件 / 退出登录）+ 外观与显示（主题 `.theme-pick`、浮动日志、高级目标卡）+ `CONFIG_GROUPS` 分组配置
    （消息接收 / 转发内容 / 默认目标与发送者过滤 / 限流与过滤 / 运行）+ `.savebar` 底部保存条（脏检查）；工程类键
    （`gateway_mode`、`login_backend`、`mfa_mode`、`device_id`、`self_uid`、Cookie 等）保留在 schema 中但不渲染。
- **配置表单**：`ConfigField` 按 `SELECTS` / `UMO_KEYS` / `CHIP_KEYS` 与值类型渲染下拉 / 开关 / 数字 / 会话选择 / 名单 chips / 文本框。
- **登录弹窗**：`LoginModal` 已登录显示「已登录」勾选与昵称（`GET profile`），不再常驻短信验证码框；
  仅当 `store.mfaWaiting`（`status.mfa_waiting`）为真时显示验证码输入，并显示掩码手机号 `mfa_mobile`。
- **状态与动作**：`composables/store.js`（全局单例 store、主题、图标 `ICONS`、导航 `NAV`/`TITLES`、通俗文案映射 `ST_MAP`/`RECEIVER_STATES`/`LABELS`/`SELECTS`/`CONFIG_GROUPS`/`CONFIG_KEYS`/`umoText`）、
  `actions.js`（`refreshStatus` 同步 `receiver`/`recovery`/`mfaWaiting`/`mfaMobile`、`loadProfile`、`triggerRecovery`、`saveConfig` 返回结果、`scheduleLiveSave`）、`bootstrap.js`。
- **依赖清理**：`@vue-flow/*`、`gridstack`、`vue-draggable-plus` 不再被引用（保留在 `package.json`，构建不打包）；
  旧组件 `Sidebar/MobileNav/flow/grid/blocks/cards/test/CardsTestTab/ConfigTab/OverviewTab` 与 `useBlocks/useMediaQuery` 已删除；
  1.56.0 又删除 `ReceiverTab/MonitorTab/LogsTab/RoutesTab/CardsTab/FriendsTab/GroupsTab/PolicyTab`。
- **后端配合**：`CodeWaiter.waiting/mobile`、`Gateway.mfa_waiting/mfa_mobile`，`GET status` 新增 `mfa_waiting`、`mfa_mobile`。

---

## 15. 测试与 CI（1.50.0）

### 15.1 目录与桩
```
tests/
├── __init__.py
├── helpers.py      # astrbot.* 最小桩（api/event/message_components/star/web/astrbot_path）
│                   # FakeContext（记录 send_message、fail_targets/failures_left）、FakeGateway
│                   # make_msg / make_config（独立临时 data 目录）
├── conftest.py     # fixtures: fake_context / fake_gateway / msg_factory / config_factory
└── test_*.py       # 各模块用例
```

`helpers.py` 导入时即安装桩到 `sys.modules`（`_install_astrbot_stubs`），`dyf_core` / `dyf_gateway` 可在无 AstrBot 的
CI 环境导入。`pytest.ini` 配置 `pythonpath=.`、`testpaths=tests`。

### 15.2 覆盖模块
- 转换器分类（`converter._classify`、群聊/单聊、跳过类型）；
- 路由匹配、多目标与 `_migrate_tgt_cards`；
- 去重键优先级与窗口；
- `MessageSender.normalize_target` / `is_qq_official_group_target` 与 markdown 行为；
- `MessageBuilder` 积木渲染/校验/`build_chain`/`build_template_chains`；
- `ForwardManager.handle` 编排：准入丢弃原因、去重/限流/无路由、多目标、连接级模板卡、媒体分批、全失败才告警；
- `CacheManager` 原子写盘/损坏容错/attempts 持久化、`RetryManager` 按 payload 配方重试与超限丢弃；
- Frontier 协议（`tests/test_frontier.py`）：Frame/LZ4/ACK 编解码、游标控制帧与 QoS2 去重、`cmd=203/301/2006`
  HTTP 请求/响应编解码、`push_from_response` 500/503/504、`message_raw` 元数据透传、`FrontierInboxSync` seed/补拉/十进制比较；
- `DashboardApi` 路由注册（30 个唯一路由）与配置/模板/接收器接口（基于 `FakeContext.register_web_api`）。

### 15.3 CI（`.github/workflows/ci.yml`）
1. 安装 Python 与依赖（含 pytest、ruff）；
2. `ruff check .`（`ruff.toml`，`tests/**` 放宽惯用写法）；
3. `python -m compileall` 校验语法；
4. `pytest`；
5. `web/`：`npm ci` + `npm run build` 验证前端可构建（产物 `views/status/`）。

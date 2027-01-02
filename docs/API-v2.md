# 控制台 API 契约（2.0）

> 前端（界面）只调用这里的接口；所有路径前缀为插件名 `douyin_dm_mover/`。
> 界面页面放在 `views/status/`，在 AstrBot 控制台的插件详情页里打开；页面里通过 `window.AstrBotPluginView.apiGet('status')` / `apiPost('rules', { rules })` 调用（endpoint 不带前缀），AstrBot 转发到 `/api/v1/plugins/extensions/douyin_dm_mover/<路径>`。
> 页面桥只支持 GET 和 POST（POST 带 JSON 请求体），所以保存规则、目标、模板和设置用 POST；`PUT` 作为等价写法保留，效果一样。
> 统一返回 JSON：成功 `{ "ok": true, ... }`，失败 `{ "ok": false, "detail": "中文说明" }`。
> 所有面向用户的文字（`*_text`、`summary`、`detail`、`label`）都是普通中文，界面直接显示即可。
> 接口内部出错时只返回 `{ "ok": false, "detail": "操作没有完成，请稍后再试" }`（不抛异常给 AstrBot），细节看 `logs` 接口。
> 2.0 的规则 / 目标 / 模板 / 设置存在数据目录的 JSON 文件里（`rules.json`、`targets.json`、`templates.json`、`settings.json`），是唯一来源。

---

## 1. 状态

### `GET status`

```json
{
  "ok": true,
  "account": {
    "state": "online",
    "state_text": "在线",
    "nickname": "搬运小号",
    "avatar": "",
    "last_error": "",
    "mfa_waiting": false,
    "mfa_mobile": ""
  },
  "receiver": {
    "state": "receiving",
    "state_text": "接收正常",
    "connected_at": 1767250000,
    "last_message_at": 1767250300,
    "messages": 342,
    "duplicates": 5,
    "errors": 0,
    "reconnects": 1
  },
  "queue": { "pending": 0, "failed": 1, "ignored": 0, "retrying": 0 },
  "counters": { "received": 342, "forwarded": 300, "failed": 1, "recovered": 12 },
  "metrics": { "...": "同 GET metrics 返回的 day / today / total / definitions" },
  "channels": [
    {
      "adapter_id": "aiocqhttp",
      "name": "NapCat",
      "type": "aiocqhttp",
      "available": true,
      "official": false,
      "last_success_at": 1767250300,
      "last_error": "",
      "last_error_at": 0,
      "sent": 300,
      "failed": 1
    }
  ],
  "heartbeat": { "ts": 1767250300, "last_tick": 1767250300, "worker_running": true },
  "pending_count": 1
}
```

状态码与中文：

| 字段 | 码 | 中文 |
|---|---|---|
| `account.state` | `stopped` / `logging_in` / `online` / `reconnecting` / `needs_login` | 未启动 / 正在登录 / 在线 / 正在重连 / 需要重新登录 |
| `receiver.state` | `stopped` / `connecting` / `receiving` / `reconnecting` / `needs_login` | 未开始接收 / 正在连接 / 接收正常 / 正在重连 / 登录已失效 |

- `queue`：`pending` 待发送（含等待重试的）、`failed` 最终失败的任务数（含已忽略的）、`ignored` 已忽略的失败数、`retrying` 失败过还在队列里等发送的任务数。
- `counters`：4 个旧口径的累计计数（收到 / 已送达 / 发送失败 / 断线补回），保留给旧调用方；界面用 `metrics`。
- `channels`：每个 QQ 发送通道一条（`available` = 当前 AstrBot 里有这个平台；`official` = QQ 官方机器人；`last_success_at` / `last_error` / `last_error_at` 是最近一次成功 / 失败）。
- `heartbeat`：投递线程最近一次醒来处理的时间（`last_tick`，没跑过为 0；`ts` 至少是当前时间），`worker_running` 投递线程是否在跑。
- `pending_count`：待处理事项条数（同 `GET pending` 的 `count`）。

### 账号

| 方法 | 路径 | 请求体 | 返回 |
|---|---|---|---|
| POST | `account/qrcode` | `{}` | `{ ok, qr: { url, image_base64, state, expires_at, detail } }` |
| POST | `account/login` | `{ "code": "123456" }` | `{ ok, detail }`（提交短信验证码） |
| POST | `account/logout` | `{}` | `{ ok, detail }` |
| POST | `account/reconnect` | `{}` | `{ ok, detail }`（重连抖音，不重载插件） |

`qr.state`：`pending`（等待扫码）/ `scanned`（已扫码，等待确认）/ `confirmed`（已确认）/ `expired`（已过期）/ `failed`（失败）。

- `qr.image_base64` 是二维码 PNG 的 base64 文本，界面拼上 `data:image/png;base64,` 后直接显示。
- `qr.url` 是二维码内容链接（平台返回时才有，可能为空）；`qr.detail` 是给人看的中文提示（如「已扫码，请在手机上确认登录」）。
- `account/qrcode` 生成二维码后立即返回；登录在后台继续，确认后账号状态自动变为 `online` 并开始接收。
- 需要短信验证码/账号密码时，`status.account.mfa_waiting` 为 `true`、`mfa_mobile` 是脱敏手机号；此时用 `account/login` 提交内容。

### 测试发送

| 方法 | 路径 | 请求体 | 返回 |
|---|---|---|---|
| POST | `test/send` | `{ "target": "aiocqhttp:GroupMessage:123456" }` 或 `{ "target_id": "tgt_xxx" }` | `{ ok, detail }` |
| POST | `targets/test` | `{ "id": "tgt_xxx" }` | `{ ok, detail, target }`（同目标卡的「测试发送」，并记下测试时间与结果） |

- 发一条「这是一条来自「抖音消息搬运」的测试消息，收到说明可以正常转发。」到该 QQ 群 / 私聊。
- `target` 写法：`平台:GroupMessage:群号`（群聊）或 `平台:FriendMessage:QQ号`（私聊）；只填纯数字群号时用第一个可用平台。平台 id 看 `platforms` 接口。
- `target_id`：直接指定一个目标资源（`targets` 接口里的 `id`）。
- 格式不对返回 `{ ok: false, detail: "目标格式不对：请填 QQ 群号，或写成「平台:群:群号」…" }`；发送失败返回 `{ ok: false, detail: "发送失败：原因" }`。

---

## 2. 规则

### `GET rules`

```json
{
  "ok": true,
  "rules": [
    {
      "id": "r1",
      "name": "视频卡片 → 福利群",
      "enabled": true,
      "fallback": false,
      "match": {
        "sources": [{ "kind": "private", "id": "123456789" }],
        "types": ["video_card"],
        "keywords_include": ["福利"],
        "keywords_exclude": ["广告"]
      },
      "targets": [
        { "target_id": "tgt_893a2ba217", "template_id": "tpl_5b36c8d490" },
        { "target_id": "tgt_d80d7ff70f", "template_id": "" }
      ]
    }
  ]
}
```

- `targets` 每一项是「目标资源引用」：`target_id` 是 `targets` 接口里的目标 `id`；`template_id` 是这条规则给这个目标用的模板（空 = 用目标自己的默认模板，再没有就用内置默认模板）。同一个目标在不同规则里可以用不同模板。
- `match.sources`：空 = 所有来源；`kind` 为 `private`（好友 uid）或 `group`（抖音群 id）。
  - `id` 为空串 `""` 表示「这一类的全部」：`{ "kind": "private", "id": "" }` = 所有私聊，`{ "kind": "group", "id": "" }` = 所有群聊。
- `match.types`：空 = 所有类型；取值 `text` / `image` / `video_card` / `emoji` / `voice` / `other`。
- `match.keywords_include` / `match.keywords_exclude`：关键词，默认空数组。每个关键词最多 30 个字、每边最多 10 个（保存时去掉首尾空白、去重）。
  - 只对消息里的文字（正文、标题、链接）做「包含」判断，不区分大小写：设了「包含」就要包含其中任一个才算命中；设了「排除」就不能包含其中任何一个。
  - 只设了「包含」时，纯图片、表情这类没有文字的消息不会命中；只设了「排除」时，没有文字的消息不受影响。
- `fallback: true` 为兜底规则：仅当没有普通规则命中时使用；**兜底规则只能有一条**，保存时后端会把兜底规则稳定排到数组最后（普通规则之间保持原有顺序）。界面把兜底固定显示在最后、不提供上下移。
- 数组顺序即普通规则的匹配顺序；一条消息可以命中多条普通规则（都会转发）。
- 目标资源被停用（`enabled: false`）后，引用它的规则不会把它解析成发送目标（这条规则可能就没有可发的目标了，消息记为「没有规则命中」跳过）。

### `POST rules/save`（或 `PUT`）—— 新建 / 修改单条规则

请求体 `{ "rule": { ...规则字段... }, "mode": "enable" }`（也可以直接把规则字段当请求体）。

- 没有 `id` = 新建（后端生成 `route_xxx`）；带 `id` 且已存在 = 修改（留在原来的位置）；带 `id` 但不存在 = 新建并沿用这个 `id`。
- **只校验这一条规则**，其它规则有问题不会挡住它。
- `mode`：`"enable"`（默认）= 启用规则，做完整校验（包括：引用的模板必须通过硬校验，并按目标所在平台校验，QQ 官方机器人媒体数锁 1）；`"draft"` = 存草稿，模板问题先不拦，只检查引用是否存在。规则本身 `enabled: false` 时按 `"draft"` 校验。
- 保存成功返回：

```json
{
  "ok": true,
  "detail": "新规则已保存，立即生效",
  "rule": { "...保存后的这一条规则..." },
  "rules": [ "...全部规则（兜底规则在最后）..." ],
  "issues": [],
  "errors": []
}
```

  - 修改时 `detail` 是「规则已保存，立即生效」；新建时是「新规则已保存，立即生效」。
  - 兜底规则 `detail` 末尾会加「（兜底规则固定排在最后）」；停用的规则 `detail` 是「规则已保存（当前是停用状态，不会转发）」。
  - 新建的规则会插在兜底规则前面；修改的规则留在原来的位置。

- 校验不通过返回 `{ ok: false, detail: "规则没有保存，请检查下面的问题", issues: ["中文问题…"], errors: [{ path, code, message }] }`，原规则不变。
  - `issues` 是 `errors` 里的 `message` 列表（给只需要文字的调用方用）。
  - `errors[].path` 指向规则草稿里的字段（如 `name`、`fallback`、`match.sources[0]`、`match.keywords_include[1]`、`targets[0]`、`targets[0].template_id`），界面据此把错误显示在对应输入框下面；`message` 是可以直接给用户看的中文。
  - `errors[].code` 取值：

| code | 含义 |
|---|---|
| `missing_name` / `name_too_long` | 规则名称为空 / 超过 60 个字 |
| `fallback_duplicate` | 已经有另一条兜底规则（会说出是哪一条） |
| `invalid_sources` / `invalid_source` | 来源列表 / 某一个来源格式不对 |
| `invalid_types` / `invalid_type` | 消息类型列表 / 某一个类型不对 |
| `invalid_keywords` / `too_many_keywords` / `keyword_too_long` | 关键词格式不对 / 超过 10 个 / 某个超过 30 个字 |
| `invalid_targets` / `no_targets` / `invalid_target` | 目标列表格式不对 / 一个目标都没有 / 某一项格式不对 |
| `target_missing` / `target_duplicate` | 目标找不到 / 同一个目标加了两次 |
| `target_draft` / `target_disabled` | 目标是草稿（还没填完）/ 目标已停用 |
| `adapter_missing` | 目标所在平台在 AstrBot 里不可用 |
| `template_missing` / `template_invalid` | 指定的模板不存在 / 模板不能用（`message` 里带具体原因） |
| `media_limit` | 模板里的图片/视频数超过平台上限（如 QQ 官方机器人每条消息最多 1 个） |
| `invalid_target_kind` / `target_invalid` | 旧式内嵌目标的类型不对 / 群号、QQ 号不是数字 |

- 兼容旧写法：目标直接写 `{ "adapter_id", "kind", "target_id", "display_name", "template_id" }`（内嵌目标）时，后端按「平台 + 类型 + 编号」复用已有的目标资源，没有就自动新建一个（`display_name` 作为目标的显示名），规则保存成目标资源引用；校验不通过时不会新建目标。
- 手动填写的目标在界面里先以这种内嵌写法留在草稿里，点保存时才变成正式的目标资源。

### `POST rules/delete`

请求体 `{ "id": "route_xxx" }`，返回 `{ ok, detail, rules }`（`rules` 是删除后的全部规则）。被目标、模板引用的东西不会跟着删除。找不到这条规则时返回 `{ ok: false, detail: "找不到这条规则（可能已经删除）", issues: [...] }`。

### `POST rules/reorder`

请求体 `{ "ids": ["r1", "r2", "r3"] }`（也可以写成 `{ "order": [...] }`），`ids` 必须是当前全部规则 id 的一个排列。

- 成功返回 `{ ok: true, detail: "规则顺序已保存，立即生效", rules }`；顺序没变时 `detail` 是「规则顺序没有变化」。
- id 集合对不上返回 `{ ok: false, detail: "规则列表已经变了，请刷新后再调整顺序", issues: [...] }`。
- 有兜底规则但没排在最后返回 `{ ok: false, detail: "兜底规则必须排在最后", issues: [...] }`。

### `POST rules/test` —— 给规则的目标发测试消息

请求体 `{ "id": "route_xxx", "target_id": "" }`（`target_id` 可省略；填了只发这一个目标）。

- 成功返回 `{ ok: true, detail: "测试消息已发到 福利群，请到那边看看收到没有。", sent, failed: 0 }`。
- 规则有多个可用目标时每个都发一条；有失败返回 `{ ok: false, detail: "已发到 1 个目标，1 个失败：通知群：原因", sent, failed }`。
- 没有登录抖音返回 `{ ok: false, detail: "还没有登录抖音，登录后才能测试发送" }`。
- 规则没有能发送的目标（目标不存在、未填完或已停用）返回 `{ ok: false, detail: "这条规则现在没有能发送的目标（目标不存在、未填完或已停用），请先改好规则再测试" }`。
- 测试消息文本：`这是一条来自「抖音消息搬运」的测试消息（规则「规则名」），收到说明可以正常转发。`

### `POST rules`（或 `PUT rules`）—— 整体替换（兼容保留）

请求体 `{ "rules": [ ... ], "mode": "enable" }`，整体替换。

- `mode` 同上；校验不通过返回 `{ ok: false, detail: "规则没有保存，请检查下面的问题", issues: ["中文问题…"] }`，原规则不变。
- 校验内容：id 唯一、来源/类型取值合法、目标资源存在且不是草稿、没有停用、模板存在且（启用时）通过硬校验、兜底规则只有一条。
- 保存成功后返回的规则顺序里，兜底规则一定排在最后。
- 新的界面只用 `rules/save`、`rules/delete`、`rules/reorder`、`rules/test` 这四个单条接口；这个整体接口留给脚本或旧调用方。

> 本地预览（`ui/mock/server.py`）用同一套字段和返回结构模拟了这四个接口（含校验、`errors`、内嵌目标自动建资源、兜底唯一）；假数据下 `rules/test` 不会真的发送，只写一条记录，目标编号为 `123456789` 的通知群会模拟发送失败。

---

## 3. 目标资源（QQ 目标）

QQ 目标独立成资源，可以被多条规则引用、单独测试、单独设默认模板。

| 方法 | 路径 | 请求体 | 说明 |
|---|---|---|---|
| GET | `targets` | — | `{ ok, targets: [...], default_adapter, platforms }` |
| POST | `targets`（或 `PUT`） | 目标字段（或 `{ "target": {...} }`） | 新建或修改一个目标，返回 `{ ok, detail, target, issues }` |
| POST | `targets/delete` | `{ "id": "tgt_xxx" }` | 删除；被规则引用时拒绝并说明是哪几条规则 |
| POST | `targets/test` | `{ "id": "tgt_xxx" }` | 按目标走一遍测试发送，记下 `last_test_at` / `last_test_ok` |

目标对象字段：

```json
{
  "id": "tgt_893a2ba217",
  "adapter": "aiocqhttp",
  "kind": "group",
  "value": "123456",
  "display_name": "福利群",
  "remark": "主群",
  "enabled": true,
  "draft": false,
  "default_template_id": "",
  "last_test_at": 1767250300,
  "last_test_ok": true,
  "adapter_name": "NapCat",
  "adapter_type": "aiocqhttp",
  "adapter_mismatch": false,
  "in_use": 2,
  "label": "福利群"
}
```

- `adapter`：AstrBot 平台实例 id；`kind`：`group`（群聊）/ `private`（私聊）；`value`：群号 / QQ 号。
- `draft: true`（或 `value` 为空）= 草稿目标：还没填完，弱化显示（`label` 为「未命名目标」或所填名字），**不能被正式规则引用**（规则保存时拒绝），但可以先存着。
- `default_template_id`：这个目标的默认模板（空 = 内置默认模板）；保存时会检查模板存在。
- 同一个「平台 + 类型 + 编号」只能有一个正式目标（草稿不算）；重复时返回已有目标的名称。
- 只读字段：`adapter_name`、`adapter_type`、`adapter_mismatch`（目标的平台不在当前可用平台里 → `true`，界面显示 warning badge）、`in_use`（几条规则在引用）、`label`（界面显示用的名字）。
- 校验：`value` 必须是数字；`adapter` 必须是当前可用平台；QQ 官方机器人只能发群聊（`kind` 只能是 `group`）。

---

## 4. 消息模板

### `GET templates`

```json
{
  "ok": true,
  "templates": [
    { "id": "tpl_default", "name": "默认模板", "blocks": [...], "builtin": true, "preset": "", "created_at": 0, "updated_at": 0 },
    { "id": "tpl_5b36c8d490", "name": "我的视频卡", "blocks": [...], "builtin": false, "preset": "video_card", "created_at": 0, "updated_at": 0 }
  ],
  "presets": [
    { "id": "group_card", "name": "群消息卡", "description": "…", "blocks": [...] },
    { "id": "video_card", "name": "视频卡片（封面+链接）", "description": "…", "blocks": [...] },
    { "id": "text_alert", "name": "纯文本提醒", "description": "…", "blocks": [...] }
  ],
  "placeholders": [
    { "name": "source", "label": "来源平台（抖音）" },
    { "name": "time", "label": "消息时间（时:分）" },
    { "name": "nickname", "label": "发送者昵称" },
    { "name": "group", "label": "群名（私聊为空）" },
    { "name": "title", "label": "标题（视频卡 / 图集才有）" },
    { "name": "desc", "label": "正文 / 描述" },
    { "name": "body", "label": "正文原文" },
    { "name": "link", "label": "链接" },
    { "name": "image", "label": "图片地址" },
    { "name": "video", "label": "视频地址" },
    { "name": "voice", "label": "语音地址" }
  ],
  "limits": { "max_media": 9, "official_max_media": 1, "max_buttons_per_row": 5, "max_length": 1000 }
}
```

- `tpl_default` 是内置默认模板（`builtin: true`，不能改、不能删，可以复制后改），内容等价于 2.0 之前的固定格式。
- 模板结构：流式纵向容器（`blocks` 数组，按顺序从上到下）+ `row` 行容器 + 语义积木。

积木类型（`type`）：

| 分类 | 类型 | 字段 | 说明 |
|---|---|---|---|
| 容器 | `column` | `children` | 纵向容器（一般顶层直接用 `blocks`） |
| 容器 | `row` | `children` | 行容器：横向排列文字类积木或按钮；不能放容器、媒体、装饰 |
| 文字 | `text` | `text` | 自定义文字（可含占位符） |
| 文字 | `title` / `desc` / `link` | `text`（缺省 `${title}` / `${desc}` / `${link}`） | 标题 / 描述 / 链接 |
| 文字 | `source` / `time` / `nickname` / `group` | — | 来源平台 / 时间 / 昵称 / 群名 |
| 文字 | `info` | — | 信息行：`[抖音] 昵称 · 时:分`（群聊为 `[抖音群] 群名 · 昵称 · 时:分`） |
| 媒体 | `image` / `video` / `voice` | `source`（`media` = 用消息里的；`url` = 固定地址）、`url` | 图片 / 视频 / 语音 |
| 交互 | `button` | `label`、`url`（可含占位符）、`style`（`primary` / `default` / `success` / `danger`） | 按钮，只能放在纵向流程最后面 |
| 装饰 | `divider` / `gap` | `size`（间距，1–64） | 分割线 / 间距 |

每个积木都有唯一的 `id`（迁移 / 校验 / 界面定位用）。

占位符统一写成 `${...}`：`source`、`time`、`nickname`、`group`、`title`、`desc`、`body`、`link`、`image`、`video`、`voice`。取到空值（例如私聊没有标题、普通消息没有链接）时不产生空行。

### 校验：硬错误与软警告

校验器返回问题列表，每条都带积木定位：

```json
{ "path": "blocks[1]", "block_id": "b_btn", "severity": "error", "code": "buttons_per_row", "message": "一行最多放 5 个按钮（这一行有 6 个）", "expected": 5 }
```

- `path`：积木在模板里的位置（`blocks[1]`、`blocks[2].children[0]`）；`block_id`：积木 id；`severity`：`error`（硬错误）/ `warning`（软警告）；`code`：程序判断用的码；`message`：中文说明；`expected`：期望值（数字或说明文字，可能为空串）。

硬错误（阻止保存 / 启用 / 发送）：

| `code` | 含义 |
|---|---|
| `missing_name` / `missing_block_id` / `duplicate_block_id` | 模板没名字 / 积木缺 id / 积木 id 重复 |
| `invalid_block` / `invalid_field` / `missing_field` / `invalid_child` | 未知积木类型 / 字段取值不对 / 缺必填字段 / 行容器里放了不允许的积木 |
| `unknown_placeholder` | 未知占位符（`message` 里带可用占位符清单，`expected` 是可用列表） |
| `buttons_per_row` | 一行超过 5 个按钮 |
| `button_row_mixed` | 按钮和其他积木混在同一行 |
| `video_count` / `video_position` | 视频超过 1 个 / 视频不在首位或末位 |
| `button_position` | 按钮不在最后（按钮后面还有其他积木） |
| `media_limit` | 图片 + 视频数量超过当前平台上限（QQ 官方机器人固定锁 1，NapCat 等为设置里的每批上限，默认 9） |

软警告（可以存草稿、可以继续用，界面显示徽标）：

| `code` | 含义 |
|---|---|
| `empty_template` | 模板里没有积木 |
| `empty_container` | 容器是空的 |
| `no_content` | 只有装饰（分割线 / 间距），没有能发出去的内容 |
| `text_too_long` | 单条文本超过长度上限（`expected` 形如 `≤ 1000 字`），建议按换行拆分 |

平台联动：校验 / 预览时可以带 `platform_type`（如 `qq_official`），QQ 官方机器人媒体数强制锁 1 并禁用输入；`max_media` 默认取设置里的「每批最多媒体数」。

### `POST templates`（或 `PUT templates`）

请求体：模板对象（或 `{ "template": {...} }`），可带 `platform_type`（如 `qq_official`，只用于这次保存的校验，不会写进模板本身）。

- 新建：不带 `id`，或 `{ "preset": "video_card", "name": "我的视频卡" }`（从预设复制一份，积木 id 重新生成）。
- 修改：带 `id`。
- 内置默认模板不能修改（`detail` 会说明）。
- 硬错误不保存：返回 `{ ok: false, detail: "模板没有保存，请先修正标红的问题", issues: [...], warnings: [...] }`。
- 软警告允许保存：返回 `{ ok: true, detail: "模板已保存（有提示项，可以继续使用）", template, issues: [], warnings: [...] }`。
- `platform_type` 为 `qq_official`（QQ 官方机器人）时，图片 + 视频总数超过 1 个会报 `media_limit` 硬错误并拒绝保存；不带时按设置里的「每批最多媒体数」校验。

### `POST templates/delete`

请求体 `{ "id": "tpl_xxx" }`。内置默认模板不能删；被规则或目标默认模板引用时拒绝并说明。

### `POST templates/preview`

请求体：模板对象 / `{ "template_id": "tpl_xxx" }` / `{ "preset": "text_alert" }`，可带 `sample`（示例消息覆盖项：`source_kind`、`group`、`nickname`、`title`、`desc`、`link`、`time` 等）和 `platform_type`。不需要先保存。

```json
{
  "ok": true,
  "issues": [...],
  "errors": [...],
  "warnings": [...],
  "rendered": { "text": "…", "lines": ["…"], "media": [{ "type": "image", "url": "…", "cover": "" }], "empty": false },
  "max_length": 1000,
  "max_media": 9,
  "fallback": false
}
```

- 预览和实际发送走同一套渲染（`core/templates.py` 的 `render_template`）。
- 有硬错误时 `fallback: true`，`rendered` 用内置默认模板渲染，方便看「回退后会是什么样」。
- 消息模板页的两种示例消息：`{ "source_kind": "private" }`（私聊 · 视频分享）和 `{ "source_kind": "group", "group": "福利群", "nickname": "小红", "title": "", "desc": "大家好，这是群里的示例消息。", "link": "" }`（群聊 · 文字消息）。

---

## 5. 待处理事项

需要用户处理的事情集中在这里：发送失败（正在自动重试 / 已放弃）、抖音登录失效、媒体下载失败、语音转码失败。

### `GET pending`

```json
{
  "ok": true,
  "count": 2,
  "items": [
    {
      "id": "job:job_abc",
      "job_id": "job_abc",
      "type": "send_failed",
      "type_text": "发送失败",
      "status": "failed",
      "status_text": "已放弃",
      "summary": "发送到 福利群 失败：NapCat 没连上",
      "message_id": "c1:m1",
      "route_id": "r1",
      "target": "aiocqhttp:group:123",
      "target_text": "福利群",
      "error": "NapCat 没连上",
      "attempts": 4,
      "failure_kind": "retryable",
      "retryable": true,
      "ignorable": true,
      "next_retry_at": 0,
      "created_at": 1767250000,
      "updated_at": 1767250000,
      "actions": ["retry", "ignore"],
      "detail": { "job_id": "job_abc", "message_id": "c1:m1", "route_id": "r1", "target": "aiocqhttp:group:123", "error": "NapCat 没连上", "attempts": 4, "failure_kind": "retryable" }
    },
    {
      "id": "issue:abc123",
      "type": "media_download_failed",
      "type_text": "媒体下载失败",
      "status": "open",
      "status_text": "待处理",
      "summary": "阿明 的图片消息里有一张图片下载失败：链接已过期",
      "target": "aiocqhttp:group:123",
      "target_text": "福利群",
      "retryable": true,
      "ignorable": true,
      "next_retry_at": 0,
      "actions": ["retry", "ignore"],
      "detail": { "job_id": "job_media", "message_id": "c1:m2", "target": "aiocqhttp:group:123", "url": "https://…", "media_index": 1, "error": "链接已过期", "source": { "kind": "private", "chat_id": "1", "chat_name": "阿明" } }
    },
    {
      "id": "login",
      "type": "login_expired",
      "type_text": "抖音登录失效",
      "status": "open",
      "status_text": "需要重新扫码",
      "summary": "抖音登录已失效，需要重新扫码登录",
      "detail": { "last_error": "登录已失效，请重新扫码登录" },
      "retryable": false,
      "ignorable": false,
      "next_retry_at": 0,
      "actions": ["relogin"],
      "created_at": 1767250000,
      "updated_at": 1767250000
    }
  ]
}
```

| `type` | `type_text` | `id` 约定 | `actions` |
|---|---|---|---|
| `send_failed` | 发送失败 | `job:<job_id>` | 已放弃且可重试：`["retry", "ignore"]`；不可重试：`["ignore"]`；正在重试中：`[]` |
| `login_expired` | 抖音登录失效 | `login` | `["relogin"]`（没有重试 / 忽略） |
| `media_download_failed` | 媒体下载失败 | `issue:<id>` | 带 `detail.job_id`（能重新拉取）：`["retry", "ignore"]`，`retryable: true`；没有 `job_id`：`["ignore"]` |
| `voice_transcode_failed` | 语音转码失败 | `issue:<id>` | `["ignore"]` |

- `status`：发送失败为 `failed`（已放弃）/ `retrying`（正在自动重试或刚手动重试，`status_text` 为「正在自动重试」）；其它为 `open`（待处理）。
- `failure_kind`：`retryable`（可重试）/ `uncertain`（不确定是否已送达，可手动再试）/ `non_retryable`（再试也没用：平台不存在、消息为空、目标不存在等）。
- `retryable: true` 对 `retryable` / `uncertain` 且当前不在重试中、未忽略的发送失败开放；媒体下载失败带 `detail.job_id` 时也开放（界面按钮叫「重新拉取」）。
- `next_retry_at`：正在自动重试时的下次尝试时间，否则 0。
- 已忽略的不再出现在 `items` 里；对应活动记录保留，可以用 `POST pending/restore` 撤销忽略。

### `POST pending/retry`

请求体 `{ "id": "job:job_abc" }`。

- 立即重试：把同一条失败任务放回发送队列立刻发，**复用同一个任务、同一个幂等键和已保存的本地内容**，不重新下载、不生成新的幂等参数；只对 `retryable` / `uncertain` 开放。
- 媒体下载失败（`issue:<id>` 且带 `detail.job_id`）：把对应任务重新放回队列、重新拉取媒体再发送一次，同时把这条问题标为已处理（记一条 `state` 活动）；没有 `job_id` 的仍返回不可重试。
- 返回 `{ ok, detail, item, changed }`：`item` 是这条事项的最新状态；重复点不会产生重复任务（`changed: false`，`detail` 说明「已经在发送队列里了」）。
- 不可重试的返回 `{ ok: false, detail: "这种失败重试也没用，请检查原因后忽略", item, changed: false }`；已忽略 / 已不在队列的返回 `ok: true, changed: false` 并说明。
- 手动重试会清掉这个目标的发送冷却，马上重发。

### `POST pending/ignore`

请求体 `{ "id": "job:job_abc" }`（或 `issue:<id>`）。

- 忽略 = 标为已处理，不再出现在待处理里；活动记录保留，并写一条 `ignored` 事件。
- 忽略后的发送失败仍计入「发送失败」统计，单列「已忽略」，不计入待处理数。
- 幂等：重复忽略返回 `{ ok: true, detail: "这条已经忽略过了", item, changed: false }`，不会重复写事件。
- 登录失效不能忽略（`ok: false`）。

### `POST pending/restore`

请求体 `{ "id": "job:<job_id>" }`（发送失败）或 `{ "id": "<issue_id>" }`（其它问题，即 `GET pending` 里该条的 `id`，也是 `ignored` 活动 `detail.issue_id` 的值）。

- 撤销忽略：发送失败重新出现在待处理里（可重试的恢复「立即重试」，仍计入发送失败统计）；媒体等问题恢复为待处理。
- 记一条 `state` 活动（摘要「已撤销忽略…」）；返回 `{ ok, detail, item, changed }`。
- 登录失效不能撤销（`ok: false`）；找不到（已清理）或本来就没被忽略的返回说明，`changed: false`。
- 界面入口：「记录 → 已忽略」里每条记录上的「撤销忽略」。

### `POST pending/retry_all`

请求体 `{}`。把可重新拉取的媒体下载失败（重新拉取媒体再发一次，同时把对应问题标为已处理）和可重试 / 不确定的发送失败批量放回队列，不可重试的跳过。返回 `{ ok, retried, media_retried, skipped, detail }`：`retried` 是放回队列的总数（含重新拉取的媒体问题），`media_retried` 是其中媒体下载失败的数量。界面按钮叫「全部重试 / 重新拉取」，点击前会再确认一次。

---

## 6. 指标

### `GET metrics`

```json
{
  "ok": true,
  "day": "2027-01-02",
  "today": { "received": 3, "matched": 2, "forwarded": 1, "partial": 0, "failed": 1, "media_failed": 0, "ignored": 0, "abandoned": 1, "recovered": 2, "skipped": 1, "skipped_duplicate": 1, "skipped_no_rule": 0, "skipped_empty": 0, "retrying": 0 },
  "total": { "...": "同 today，累计" },
  "definitions": { "received": "实时收到的消息（不含断线补回）…", "...": "每个指标的中文口径" }
}
```

口径：

| 字段 | 口径 |
|---|---|
| `received` | 实时收到的消息（含重复推来的、没命中规则的；不含断线补回）。`received = skipped + forwarded + partial + failed + media_failed + 待出结果` |
| `matched` | 命中规则并生成发送任务的消息（`received − skipped`，即流程里「命中规则 / 排版并排队」的条数） |
| `forwarded` | 消息级：所有目标都发送成功的消息（界面叫「已送达」） |
| `partial` | 消息级：部分目标成功、部分失败的消息（单独计，不算 `forwarded`） |
| `failed` | 消息级：所有目标都发送失败的消息（已忽略的也算在内）；**只统计当天新失败的**（按结算时间算），之前还没处理的「已放弃」不计入今日失败（见 `abandoned`）；只算消息本身没发出去，媒体下载失败、登录失效等问题不算在这里 |
| `media_failed` | 消息级：媒体下载失败、没能发送的消息（**单列**，不算在 `failed` 里）；媒体下载失败问题第一次入库时累加，处理进度见 `GET pending`，活动记录里对应 `media_failed`（界面筛选叫「媒体失败」） |
| `ignored` | 已忽略的发送失败（仍算失败，不再提醒；今日按忽略时间算） |
| `abandoned` | 此刻还没处理（未忽略）的「已放弃」发送失败任务数（含今天以前失败的；`today` 与 `total` 都等于当前值，不是累计，也**不计入** `failed`） |
| `recovered` | 断线补回的消息，只记录不转发（单列，不计入 `received`） |
| `skipped` | 未转发并跳过的消息 = `skipped_duplicate` + `skipped_no_rule` + `skipped_empty` |
| `skipped_duplicate` | 重复消息（去重窗口内），已跳过 |
| `skipped_no_rule` | 没有规则命中，已跳过 |
| `skipped_empty` | 没有可发送的内容，已跳过 |
| `retrying` | 此刻失败过、还在队列里等自动重试的发送任务数（今日 = 当前值，不是累计） |

- 时间戳存 UTC；`today` 按服务器本地日期派生（本地 0 点重置），`total` 累计不重置。
- 重试成功后消息级结果会修正（例如 `failed` → `forwarded`），计数随之加减；`ignored` 是单列，不影响 `failed`。
- 对账：`收到 = 已跳过 + 已送达 + 部分成功 + 发送失败 + 媒体下载失败`（有还在排队 / 等待重试的消息时，差额就是「待出结果」）；媒体下载失败单列，不算在发送失败里。界面首页的流程条、对账行和指标卡都按这个公式显示。
- 首页待处理里的「已放弃」发送失败与 `failed` 口径不同：`failed` 是「今天新失败的消息数」，`abandoned` 是「此刻还留在待处理里的已放弃任务数」（可能来自昨天或更早）。首页「发送失败」指标卡注明「只算今天新失败的」，并单列一张「已放弃待处理」卡片说明它不计入发送失败；重试成功或忽略后 `abandoned` 减少，`failed` 只在当天结算时加减。
- 旧口径：`queue.record_outcome` 记录每条「消息 × 目标」的结果，一条消息的所有目标都有最终结果后结算一次（`forwarded` / `partial` / `failed`），结果变化时返回（之前，现在）供计数做加减。

---

## 7. 设置

### `GET settings`

返回 `{ ok, settings: { ... } }`，键见 `douyin_mover/core/defaults.py` 的 `DEFAULT_SETTINGS`：

`rate_limit_per_target_per_min`、`rate_limit_global_per_min`、`dedupe_window_seconds`、`retry_max_attempts`、`retry_backoff_seconds`、`recovery_enabled`、`recovery_conversations`、`recovery_messages`、`max_message_length`、`max_media_per_batch`、`log_level`、`alert_target`。

关键口径：

- **重试**：`retry_max_attempts` 是「最多尝试 N 次（含首次）」，默认 4；`retry_backoff_seconds` 是**第 1 次失败后、第 2 次失败后……各等多少秒**，个数必须等于 `N − 1`（N = 1 时为空列表 `[]`，表示失败后不自动重试）；默认 `[5, 30, 120]`。`N = 4` 即：首次失败后等 5 秒再试，再失败等 30 秒，再失败等 2 分钟，之后不再重试，记为发送失败。
- **长文字**：`max_message_length` 范围 1–3500（QQ 单条消息安全线），默认 1000；超过不会截断丢内容，发送时按换行拆成多条 QQ 消息（单条不超过该值且不超过 3500）。
- **媒体数**：`max_media_per_batch` 范围 1–30，默认 9；只对 NapCat 等非官方平台生效，QQ 官方机器人每条消息固定 1 个媒体（由系统锁定）。

### `POST settings`（或 `PUT settings`）

请求体 `{ "settings": { ... } }`，只传要改的键；保存后热应用（不重载插件）。返回 `{ ok, detail }`，校验不通过时返回 `{ ok: false, detail, issues: ["中文问题…"] }`。当前有 QQ 官方机器人平台时，`max_media_per_batch > 1` 会在 `detail` 里提示「QQ 官方机器人每条消息仍最多 1 个媒体，不受这项影响」。

- 重试间隔个数与尝试次数不一致时返回 `issues`（例如「重试间隔的个数要和尝试次数对应：最多尝试 4 次（含首次）需要 3 个间隔，现在有 2 个」）；只改其中一个键时按保存后的最终配置校验。
- 保存和读取时都会归一化（`core/defaults.py` 的 `normalize_settings`）：尝试次数为 1 时清空间隔；间隔多了截断、少了用最后一个（没有就用 5 秒）补齐，保证 `len(retry_backoff_seconds) == retry_max_attempts − 1`；`max_message_length` 限制在 1–3500。

### `POST alert/test`

请求体 `{}`。按**已保存**的 `alert_target` 发一条测试告警（走 AstrBot 现有通知通道 `context.send_message`，不走 5 分钟冷却，不影响告警状态）。

- 返回 `{ ok, detail }`：`detail` 是中文结果，如「测试告警已发到 福利群，请到那边看看收到没有」；没有配置告警会话或发送失败时 `ok: false` 并说明原因。
- 想测试刚改的会话，先保存设置再点「发送测试告警」。

---

## 8. 活动与日志

### `GET activity`

查询参数：`kind`（`received|forwarded|failed|media_failed|recovered|state|skipped|ignored`）、`ok`（`true|false`）、`q`（关键词）、`limit`（默认 100，最多 500）。

```json
{
  "ok": true,
  "counts": { "received": 1, "forwarded": 2, "failed": 2, "media_failed": 1, "skipped": 2, "recovered": 1, "ignored": 1, "state": 1 },
  "total": 11,
  "events": [
    {
      "ts": 1767250300,
      "kind": "forwarded",
      "kind_text": "已送达",
      "ok": true,
      "summary": "消息已发到 福利群",
      "detail": { "message_id": "…", "route_id": "r1", "target": "…", "attempts": 1 }
    },
    {
      "ts": 1767250000,
      "kind": "recovered",
      "kind_text": "断线补回",
      "ok": true,
      "summary": "连接断开后重连，离线约 2 分 10 秒，补回 3 条消息（1 个会话），只记录不转发",
      "detail": {
        "reason": "disconnect",
        "reason_text": "连接断开后重连",
        "gap_seconds": 130,
        "conversations": 1,
        "recovered": 3,
        "ok": true,
        "note": "",
        "conversations_detail": [
          { "chat_id": "…", "chat_name": "阿明", "kind": "private", "count": 3 }
        ]
      }
    }
  ]
}
```

`counts`：各 `kind` 的条数（整张活动表 `GROUP BY kind` 统计，8 个类型都返回，没有的为 0），不受 `kind` / `q` / `ok` 筛选影响；`total` = 各类型之和 = 全部记录数。每条活动记录只有一个 `kind`（收到并排队 / 已送达 / 发送失败 / 媒体下载失败 / 已忽略 / 断线补回 / 状态变化 / 已跳过），所以界面筛选胶囊上的数字一定加得平：「全部」用 `total`，各类型用 `counts[kind]`（界面把 `received` 叫「收到并排队」，表示只算「收到消息、已加入发送队列」这类记录，之后的结果是另一条记录）。

活动事件（`kind` / `kind_text`）与 `detail` 字段（界面按需展示，没有的不显示）：

| `kind` | `kind_text` | `summary` 示例 | `detail` 字段 |
|---|---|---|---|
| `received` | 收到消息 | `收到 阿明 的 文本，已加入发送队列（1 个目标）` | `message_id`、`kind`、`source{kind,chat_id,chat_name,sender_name}`、`routes`（规则 id 列表）、`targets`（目标键列表）、`jobs`（新入队任务数） |
| `forwarded` | 已送达 | `消息已发到 福利群` | `message_id`、`route_id`、`target`、`attempts` |
| `failed` | 发送失败 | `发送失败（通知群）：原因` | 同上 + `error`（失败原因，中文）、`failure_kind` |
| `media_failed` | 媒体下载失败 | `媒体下载失败（福利群）：阿明 的图片消息里有一张图片下载失败：链接已过期` | `issue_id`、`type`（`media_download_failed`）、`summary`（问题摘要）、`message_id`（原消息编号）、`target`（目标键）、`url`（媒体链接）、`media_index`（第几个媒体，从 1 开始）、`error`（失败原因）、`source{kind,chat_id,chat_name,sender_name}`（来源会话）、`job_id`（有则可用于重新拉取） |
| `skipped` | 已跳过 | `收到 阿明 的 文本，没有规则命中，已跳过` / `……，重复消息，已跳过` / `……，没有可发送的内容，已跳过` | `message_id`、`kind`、`source{…}`、`reason`（`no_rule` / `duplicate` / `empty`）、`reason_text` |
| `ignored` | 已忽略 | `已忽略发送失败（通知群）：原因` / `已忽略媒体下载失败：…` | `job_id`、`message_id`、`route_id`、`target`、`error`（发送失败）；或 `issue_id`、`type`、`summary`（其它问题）。撤销忽略用 `POST pending/restore`：`job:<job_id>` 或 `issue_id` |
| `recovered` | 断线补回 | 同 `RecoveryReport.summary()` | 同 `recovery/run` 返回的 `report` |
| `state` | 状态变化 | `抖音账号「搬运小号」：在线` / `……：需要重新登录（原因）` / `发送到 通知群 已恢复正常（之前连续失败 1 次）` / `已把发送失败重新加入队列（福利群）` / `已撤销忽略（通知群）` | 账号状态：`state`、`state_text`、`nickname`、`last_error`；发送恢复：`target`、`failures`；手动重试 / 撤销忽略：`job_id`、`message_id`、`target`（撤销问题：`issue_id`、`type`） |

- `summary` 里的目标用「目标显示名」（如 `福利群`、`通知群`）；完整叫法（名字 + 平台 + 群聊/私聊 + 编号）由界面用 `detail.target` 解析，各页面统一。
- 同一个 `message_id × 目标` 只在最终有结果时记一次（发送成功或进死信），中间重试不记活动、不告警。
- 状态重复上报（相同状态与错误）不会重复记活动；每次「在线 → 需要重新登录」告警一次。
- 去重跳过的重复消息记一条 `skipped` 活动，同时累加计数。
- 媒体下载失败问题**第一次入库**时写一条 `media_failed` 活动（`ok: false`，`summary` 带目标显示名与问题摘要）并累加 `media_failed` 计数；同一问题重复上报（同类型 + 同摘要）只更新已有问题，不重复写活动、不重复计数。首页待处理卡片的「查看关联记录」会跳到记录页并自动选中「媒体失败」筛选。
- 断线补回的消息不转发，只记一条 `recovered` 活动（带原因与补回明细）并计入 `recovered` 指标；界面统一叫「断线补回（仅记录，不转发）」，不计入「收到」。

告警规则（避免刷屏）：

- 同一类问题（同一个目标的发送失败、抖音登录失效）5 分钟内只提醒一次，活动记录照记；冷却时间保存在数据文件里，重启不会重新提醒一遍。恢复（重新上线 / 发送成功）后冷却清零，下次再出问题马上提醒。
- 某个目标连续发送失败时会先暂停这个目标（30 秒起，每次翻倍，最长 5 分钟），期间其它目标照常发送；恢复后记一条 `state` 活动并提醒一次「发送已恢复正常」。手动重试会清掉冷却。
- 告警只有真的发出去（配置了告警会话且发送成功）才开始冷却；没发出去的下一条失败会再试。

### `GET logs`

查询参数：`level`（`ALL|DEBUG|INFO|WARNING|ERROR`）、`q`、`limit`（默认 200，最多 500）。

返回 `{ ok, lines: [{ ts, level, msg }] }`。

### `POST recovery/run`

立即补拉（只记录不转发）。返回 `{ ok, detail, report: RecoveryReport | null }`（`report` 字段同 `activity` 里 `recovered` 事件的 `detail`）。

- `report.ok` 为 `false` 表示这次补拉/建立位置记录没完成，原因在 `report.note`（面向用户的中文）。
- `report.conversations`：有补回消息时是涉及的会话数；没有补回时是检查过的会话数。
- `report.reason` 取值与中文：`first_connect`（首次连接，建立位置记录）、`disconnect`（连接断开后重连）、`heartbeat_timeout`（长时间没有收到数据，判定连接僵死）、`server_close`（服务器主动断开）、`manual`（手动补拉）、`unknown`（未知原因）。

---

## 9. 数据源（只读）

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `friends` | `{ ok, friends: [{ uid, nickname, remark_name }] }` |
| GET | `groups` | `{ ok, groups: [{ group_id, name, member_count, members: [{ uid, nickname, role }] }] }` |
| GET | `platforms` | `{ ok, platforms: [{ id, name, type }] }` |

---

## 10. 旧数据转换

### `POST migrate/legacy`

手动重新执行旧数据转换（只补空文件，不覆盖已有 2.0 数据；幂等，重复执行不会产生重复目标 / 模板）。

```json
{
  "ok": true,
  "report": {
    "migrated": true,
    "reason": "已转换旧数据",
    "routes": 6,
    "targets": 8,
    "templates": 1,
    "fallback_routes": 1,
    "settings": 12,
    "warnings": ["规则「没有目标」没有目标，已跳过"],
    "dropped": ["keyword_filters：关键词过滤（2.0 不支持关键词过滤）"],
    "discarded": [
      { "template": "图文卡", "template_id": "tpl_5b36c8d490", "block_id": "", "type": "layout", "reason": "固定坐标 / 固定行高不迁移（已按原顺序改为流式排列）" },
      { "template": "图文卡", "template_id": "tpl_5b36c8d490", "block_id": "e", "type": "kind:unknown_kind", "reason": "无法识别的积木类型" }
    ],
    "merged_targets": ["规则「乙」重复写了目标「aiocqhttp:group:1」，已合并到已有目标"],
    "fallback_templates": ["空模板"],
    "presets": ["group_card", "video_card", "text_alert"],
    "ignored_keys": ["douyin_cookies", "device_id"],
    "files": ["targets.json", "templates.json", "rules.json", "settings.json"],
    "backup": "migration_backup_20270102-103000.json",
    "fingerprint": "…"
  }
}
```

转换规则：

- **目标资源**：旧规则里内嵌的目标按「平台 + 类型 + 编号」去重，自动生成目标资源（id 确定：`tgt_` + 哈希），规则改成引用目标资源；重复的目标合并并记在 `merged_targets`。
- **模板**：旧模板（有积木的）尽力转成新的流式模型（扁平积木按原顺序排成纵向流程，同一行的文字 / 按钮合并成 `row` 行容器，旧占位符 `{source}` → `${source}`、`{peer_name}` → `${nickname}` 等）；无法映射的积木丢弃并写入 `discarded`（带模板名、积木 id、类型、原因）；固定坐标 / 固定行高不迁移（记 `discarded` 的 `layout` 项）；转换后校验不过（例如视频不在首尾）的旧模板回退默认模板并记在 `fallback_templates` 与 `warnings`。`auto` 模板（旧版自动生成的）不迁移。迁移幂等。
- **模板卡**：旧规则的 `tgt_cards` / `template_card` 映射为「规则目标 → 模板引用」（`template_id`）；停用 / 缺失 / 不存在的卡回退默认模板并在 `warnings` 里说明。
- 报告字段：`migrated` 本次是否真的写入、`reason` 原因、`routes` / `targets` / `templates` / `settings` 数量、`fallback_routes` 回退默认模板的规则数、`discarded` 丢弃的旧模板积木、`merged_targets` 合并的重复目标、`fallback_templates` 回退默认模板的旧模板、`presets` 可用预设、`ignored_keys` 没迁移的工程配置键名、`files` 本次写出的文件、`backup` 旧数据快照、`fingerprint` 旧数据指纹。

---

## 11. 预览用假数据

界面源码在 `ui/`（Vue + Vite），打包产物输出到 `views/status/`。不启动 AstrBot 也能预览：

```bash
cd ui && npm ci && npm run build
python ui/mock/server.py          # 打开 http://127.0.0.1:8765/
```

`ui/mock/server.py` 提供打包好的页面、页面桥替身（与 AstrBot 页面桥同名的 `apiGet` / `apiPost`）和假数据接口（字段与本文档一致，全在内存里，不会发真实消息）；模板校验 / 预览直接调用 `douyin_mover.core.templates`，与真实后端同一套逻辑。

地址后可加预览专用的锚点（多个用逗号隔开，如 `#dark,drawer`）：

| 锚点 | 效果 |
|---|---|
| `#dark` | 深色主题（仅本地预览生效） |
| `#drawer` | 打开「账号与连接」抽屉 |
| `#login` | 打开扫码登录弹窗 |
| `#rules` / `#templates` / `#records` / `#logs` / `#settings` / `#advanced` | 直接打开对应页面（`#logs` 为记录页的运行日志标签，`#advanced` 为展开「高级与诊断」的设置页） |

加 `--empty` 参数启动的是**空数据**预览（刚装好插件、还没登录抖音、没有规则、没有动态和日志），界面里看到的就是真实文案和空状态：

```bash
python ui/mock/server.py --port 8766 --empty
```

---

## 12. 聊天命令（与界面并列的应急入口）

在 QQ 等聊天窗口里直接发（命令前缀按 AstrBot 设置，默认 `/`）：

| 命令 | 作用 |
|---|---|
| `/dyf status` | 查看搬运状态（账号、接收、待发送、累计） |
| `/dyf login` | 开始扫码登录（回复二维码图片与说明） |
| `/dyf code 123456` | 提交手机收到的短信验证码 |
| `/dyf logout` | 退出抖音登录并清除本机登录信息 |
| `/dyf reconnect` | 重新连接抖音（不用重载插件） |
| `/dyf recover` | 立即补拉一次（只记录，不转发） |
| `/dyf test 123456` | 往 QQ 群 123456 发一条测试消息；私聊写成 `aiocqhttp:FriendMessage:QQ号`（平台 id 看 `platforms` 接口） |

命令只回文字 / 二维码，不走大模型；文案全部普通中文。

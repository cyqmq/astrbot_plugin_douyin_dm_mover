# 控制台 API 契约（2.0）

> 前端（界面）只调用这里的接口；所有路径前缀为插件名 `douyin_dm_mover/`。
> 界面页面放在 `views/status/`，在 AstrBot 控制台的插件详情页里打开；页面里通过 `window.AstrBotPluginView.apiGet('status')` / `apiPost('rules', { rules })` 调用（endpoint 不带前缀），AstrBot 转发到 `/api/v1/plugins/extensions/douyin_dm_mover/<路径>`。
> 页面桥只支持 GET 和 POST（POST 带 JSON 请求体），所以保存规则和设置用 POST；`PUT` 作为等价写法保留，效果一样。
> 统一返回 JSON：成功 `{ "ok": true, ... }`，失败 `{ "ok": false, "detail": "中文说明" }`。
> 所有面向用户的文字（`*_text`、`summary`、`detail`）都是普通中文，界面直接显示即可。
> 接口内部出错时只返回 `{ "ok": false, "detail": "操作没有完成，请稍后再试" }`（不抛异常给 AstrBot），细节看 `logs` 接口。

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
  "queue": { "pending": 0, "failed": 1 },
  "counters": { "received": 342, "forwarded": 300, "failed": 1, "recovered": 12 }
}
```

状态码与中文：

| 字段 | 码 | 中文 |
|---|---|---|
| `account.state` | `stopped` / `logging_in` / `online` / `reconnecting` / `needs_login` | 未启动 / 正在登录 / 在线 / 正在重连 / 需要重新登录 |
| `receiver.state` | `stopped` / `connecting` / `receiving` / `reconnecting` / `needs_login` | 未开始接收 / 正在连接 / 接收正常 / 正在重连 / 登录已失效 |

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
| POST | `test/send` | `{ "target": "aiocqhttp:GroupMessage:123456" }` | `{ ok, detail }`（往该 QQ 群 / 私聊发一条「这是一条来自「抖音消息搬运」的测试消息，收到说明可以正常转发。」） |

- `target` 写法：`平台:GroupMessage:群号`（群聊）或 `平台:FriendMessage:QQ号`（私聊）；只填纯数字群号时用第一个可用平台。平台 id 看 `platforms` 接口。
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
        "types": ["video_card"]
      },
      "targets": [
        {
          "adapter_id": "aiocqhttp",
          "kind": "group",
          "target_id": "987654321"
        }
      ]
    }
  ]
}
```

- `match.sources`：空 = 所有来源；`kind` 为 `private`（好友 uid）或 `group`（抖音群 id）。
- `match.types`：空 = 所有类型；取值 `text` / `image` / `video_card` / `emoji` / `voice` / `other`。
- `fallback: true` 为兜底规则：仅当没有其他规则命中时使用。
- 数组顺序即优先级。

### `PUT rules`（或 `POST rules`，界面桥用 POST）

请求体 `{ "rules": [ ... ] }`，整体替换。后端校验（id 唯一、目标合法、来源/类型取值合法）；返回 `{ ok, detail, issues: [] }`。校验不通过时 `ok` 为 `false`、`issues` 是中文问题列表，原规则不变。

---

## 3. 消息排版

**2.0 暂不提供自定义模板**（积木那套已整体移除；文字、标题、描述、图片、视频、按钮、链接、分割线、间距等排版元素以后重新设计）。

现在使用内置固定格式，发出去的内容就是下面这样（私聊示例）：

```
[抖音] 阿明 · 14:32
标题（视频卡 / 图集才有）
正文 / 描述
https://www.douyin.com/video/123     ← 有链接才出现
```

群聊第一行是 `[抖音群] 群名 · 发送者昵称 · 14:32`；名字取不到时显示「未知用户」，不会显示账号编号。图片 / 表情 / 视频单独作为 QQ 图片或视频发送；语音以「语音：地址」文字发送。

因此**没有** `templates`、`templates/preview` 接口，规则里的目标也没有 `templates` 字段。

---

## 4. 设置

### `GET settings`

返回 `{ ok, settings: { ... } }`，键见 `douyin_mover/core/defaults.py` 的 `DEFAULT_SETTINGS`：

`rate_limit_per_target_per_min`、`rate_limit_global_per_min`、`dedupe_window_seconds`、`retry_max_attempts`、`retry_backoff_seconds`、`recovery_enabled`、`recovery_conversations`、`recovery_messages`、`max_message_length`、`max_media_per_batch`、`log_level`、`alert_target`。

### `PUT settings`（或 `POST settings`，界面桥用 POST）

请求体 `{ "settings": { ... } }`，只传要改的键；保存后热应用（不重载插件）。返回 `{ ok, detail }`，校验不通过时返回 `{ ok: false, detail, issues: ["中文问题…"] }`。

设置存在数据目录的 `settings.json`（2.0 的唯一来源）；AstrBot 插件配置页里的旧配置只作为旧数据转换的输入，改了不会影响 2.0。

---

## 5. 活动与日志

### `GET activity`

查询参数：`kind`（`received|forwarded|failed|recovered|state`）、`ok`（`true|false`）、`q`（关键词）、`limit`（默认 100，最多 500）。

```json
{
  "ok": true,
  "events": [
    {
      "ts": 1767250300,
      "kind": "forwarded",
      "kind_text": "已转发",
      "ok": true,
      "summary": "消息已发到 NapCat · 群聊 · 987654321",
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

活动事件 `detail` 字段（界面按需展示，没有的不显示）：

| `kind` | `summary` 示例 | `detail` 字段 |
|---|---|---|
| `received` | `收到 阿明 的 文本，已加入发送队列（1 个目标）`（没命中规则时为 `……，没有规则命中，未转发`） | `message_id`、`kind`、`source{kind,chat_id,chat_name,sender_name}`、`routes`（规则 id 列表）、`targets`（目标键列表）、`jobs`（新入队任务数） |
| `forwarded` | `消息已发到 NapCat · 群聊 · 987654321` | `message_id`、`route_id`、`target`、`attempts` |
| `failed` | `发送失败（NapCat · 群聊 · 987654321）：原因` | 同上 + `error`（失败原因，中文） |
| `recovered` | 同 `RecoveryReport.summary()` | 同 `recovery/run` 返回的 `report` |
| `state` | `抖音账号「搬运小号」：在线` / `……：需要重新登录（原因）` / `发送到 NapCat · 群聊 · 123 已恢复正常（之前连续失败 1 次）` | 账号状态：`state`、`state_text`、`nickname`、`last_error`；发送恢复：`target`、`failures` |

- 同一个 `message_id × 目标` 只在最终有结果时记一次（发送成功或进死信），中间重试不记活动、不告警。
- 状态重复上报（相同状态与错误）不会重复记活动；每次「在线 → 需要重新登录」告警一次。
- 去重跳过的重复消息只累加计数（状态接口里的 `receiver.duplicates`），不记活动。

告警规则（避免刷屏）：

- 同一类问题（同一个目标的发送失败、抖音登录失效）5 分钟内只提醒一次，活动记录照记；冷却时间保存在数据文件里，重启不会重新提醒一遍。恢复（重新上线 / 发送成功）后冷却清零，下次再出问题马上提醒。
- 某个目标连续发送失败时会先暂停这个目标（30 秒起，每次翻倍，最长 5 分钟），期间其它目标照常发送；恢复后记一条 `state` 活动并提醒一次「发送已恢复正常」。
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

## 6. 数据源（只读）

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `friends` | `{ ok, friends: [{ uid, nickname, remark_name }] }` |
| GET | `groups` | `{ ok, groups: [{ group_id, name, member_count, members: [{ uid, nickname, role }] }] }` |
| GET | `platforms` | `{ ok, platforms: [{ id, name, type }] }` |

---

## 7. 旧数据转换

### `POST migrate/legacy`

手动重新执行旧数据转换（只补空文件，不覆盖已有 2.0 数据）。

```json
{
  "ok": true,
  "report": {
    "migrated": true,
    "routes": 3,
    "targets": 4,
    "warnings": ["规则「xx」没有有效目标，已跳过"],
    "dropped": [
      "keyword_filters：关键词过滤（2.0 不支持）",
      "templates：旧模板「图文卡」、2 张模板卡未转换（2.0 暂不提供自定义模板，后续版本再处理）"
    ]
  }
}
```

旧模板、模板卡 2.0 暂不转换，只在 `dropped` 里列出来；转换层只写出 `rules.json` 和 `settings.json`。

---

## 8. 预览用假数据

界面源码在 `ui/`（Vue + Vite），打包产物输出到 `views/status/`。不启动 AstrBot 也能预览：

```bash
cd ui && npm ci && npm run build
python ui/mock/server.py          # 打开 http://127.0.0.1:8765/
```

`ui/mock/server.py` 提供打包好的页面、页面桥替身（与 AstrBot 页面桥同名的 `apiGet` / `apiPost`）和假数据接口（字段与本文档一致，全在内存里，不会发真实消息）。地址后加 `#dark`、`#editor`、`#login`、`#settings` 可直接看深色主题、规则弹窗、登录弹窗、展开的设置。

加 `--empty` 参数启动的是**空数据**预览（刚装好插件、还没登录抖音、没有规则、没有动态和日志），界面里看到的就是真实文案和空状态：

```bash
python ui/mock/server.py --port 8766 --empty
```

---

## 9. 聊天命令（与界面并列的应急入口）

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

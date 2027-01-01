# 控制台 API 契约（2.0）

> 前端（界面）只调用这里的接口；所有路径前缀为 `douyin_dm_mover/`。
> 统一返回 JSON：成功 `{ "ok": true, ... }`，失败 `{ "ok": false, "detail": "中文说明" }`。
> 所有面向用户的文字（`*_text`、`summary`、`detail`）都是普通中文，界面直接显示即可。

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
          "target_id": "987654321",
          "templates": ["tpl_abc", "tpl_def"]
        }
      ]
    }
  ]
}
```

- `match.sources`：空 = 所有来源；`kind` 为 `private`（好友 uid）或 `group`（抖音群 id）。
- `match.types`：空 = 所有类型；取值 `text` / `image` / `video_card` / `emoji` / `voice` / `other`。
- `targets[].templates`：模板 id 有序列表，空 = 用默认模板。
- `fallback: true` 为兜底规则：仅当没有其他规则命中时使用。
- 数组顺序即优先级。

### `PUT rules`

请求体 `{ "rules": [ ... ] }`，整体替换。后端校验（id 唯一、目标合法、模板 id 存在、来源/类型取值合法）；返回 `{ ok, detail, issues: [] }`。

---

## 3. 模板

### `GET templates`

```json
{
  "ok": true,
  "templates": [
    {
      "id": "default",
      "name": "默认模板",
      "mode": "auto",
      "blocks": [
        { "id": "b_head", "type": "text", "kind": "text", "label": "[{source}] {peer_name} · {time}", "x": 0, "y": 0 },
        { "id": "b_body", "type": "text", "kind": "text", "label": "{text}", "x": 0, "y": 44 },
        { "id": "b_image", "type": "image", "kind": "image", "label": "", "x": 0, "y": 88 },
        { "id": "b_link", "type": "button", "kind": "link", "label": "打开链接", "url": "{link}", "style": "primary", "x": 0, "y": 132 }
      ]
    }
  ]
}
```

- `mode`：`auto` / `markdown` / `media`。
- 积木 `kind`：`text` `title` `desc` `image` `image_url` `video` `video_url` `gif` `button` `link` `divider` `gap`。
- 约束：同一 `y` 的连续 `text/desc` 合并为一行（空格分隔）；同一 `y` 的按钮合并为一行（每行最多 5 个）；视频最多 1 个且在第一位或最后一位；按钮最多 5 个且在所有其他积木之后。

### `PUT templates`

请求体 `{ "templates": [ ... ] }`，整体替换。返回 `{ ok, detail, issues: [] }`。

### `POST templates/preview`

用后端真实渲染器渲染，界面只展示结果。

请求体（二选一）：

```json
{ "template": { "id": "default", "name": "默认模板", "mode": "auto", "blocks": [] }, "sample": true }
{ "template_id": "default", "sample": true }
```

返回：

```json
{
  "ok": true,
  "messages": [
    {
      "mode": "plain",
      "text": "[抖音] 阿明 · 14:32\n你好，这个视频链接还在吗？",
      "media": [{ "type": "image", "url": "https://…", "cover": "" }],
      "buttons": [{ "label": "打开链接", "url": "https://…", "style": "primary" }]
    }
  ],
  "warnings": ["未知占位符（会原样显示）：{peer_nam}"],
  "placeholders": [{ "name": "peer_name", "label": "对方昵称（私聊 = 好友；群聊 = 群成员）" }]
}
```

- `warnings`：非阻断提示（未知占位符、重复积木编号），不影响保存，界面可在预览旁标黄。
- `placeholders`：可用变量及中文说明（界面「可用变量」按钮直接渲染）。
- 占位符单遍替换：消息正文里写的 `{link}` 不会被替换，原样显示。

---

## 4. 设置

### `GET settings`

返回 `{ ok, settings: { ... } }`，键见 `douyin_mover/core/defaults.py` 的 `DEFAULT_SETTINGS`：

`rate_limit_per_target_per_min`、`rate_limit_global_per_min`、`dedupe_window_seconds`、`retry_max_attempts`、`retry_backoff_seconds`、`recovery_enabled`、`recovery_conversations`、`recovery_messages`、`max_message_length`、`max_media_per_batch`、`log_level`、`alert_target`、`default_template_id`。

### `PUT settings`

请求体 `{ "settings": { ... } }`，只传要改的键；保存后热应用（不重载插件）。返回 `{ ok, detail }`。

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
      "summary": "阿明 的 文本 已发到 NapCat · 群聊 · 987654321",
      "detail": { "message_id": "…", "route_id": "r1", "target": "…" }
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
    "templates": 2,
    "targets": 4,
    "warnings": ["规则「xx」没有有效目标，已跳过"],
    "dropped": ["keyword_filters：关键词过滤（2.0 不支持）"]
  }
}
```

---

## 8. 预览用假数据

第 7 步（界面）之前，仓库提供一份本地假数据与 mock 接口（`web` 开发用），字段与本文档一致，便于不启动 AstrBot 预览界面。

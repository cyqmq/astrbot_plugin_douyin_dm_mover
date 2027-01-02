# DESIGN.md — 抖音消息搬运插件 2.0 架构说明

> 插件名：`astrbot_plugin_douyin_dm_mover`（短标识 `douyin_dm_mover`）
> 目标平台：AstrBot（QQ 侧：NapCat `aiocqhttp` / 官方机器人 `qq_official`）
> 状态：**2.0 已发布**；接口契约见 [`docs/API-v2.md`](docs/API-v2.md)，变更记录见 [`CHANGELOG.md`](CHANGELOG.md)

---

## 1. 目标与边界

- 用抖音个人号登录态接收私信与群消息（非官方接口），按规则转发到 QQ 群或 QQ 私聊。
- 不回抖音私信、不主动发抖音、不做 QQ → 抖音反向转发。
- 可靠性：不重复转发（去重）、失败可重试、补拉回来的消息只记录不转发、所有状态都能在界面上解释。
- 面向不懂技术的用户：界面只说人话，约束由系统执行（例如 QQ 官方机器人每条消息最多 1 个图片/视频）。

## 2. 分层

```
main.py                  AstrBot 入口：生命周期（initialize / terminate）+ /dyf 命令
douyin_mover/
  core/                  纯领域，不碰网络和磁盘
    model.py             数据模型（IncomingMessage / Route / TargetResource / Template / RenderedMessage …）
    defaults.py          默认设置（限流、去重、重试、补拉、字数、日志级别、告警会话）
    router.py            规则匹配（来源 / 类型 / 关键词）
    templates.py         积木模板渲染 + 校验（按平台校验媒体数）
    validate.py          设置 / 规则 / 目标校验（规则校验带定位 path + code + message）
    policy.py / format.py  去重键、限流键、文本拆分、脱敏等
  douyin/                抖音适配
    alemonjs/            扫码登录 + 二次验证（纯 Python 移植）
    auth.py / session.py 登录态
    frontier.py / proto.py / api.py / sync.py / receiver.py   Desktop Frontier 接收 + 断线补拉
    converter.py         原始推送 → IncomingMessage
    media.py / enrich.py 视频详情补全（描述 / 封面 / 播放地址）
    group.py / user.py / names.py  群聊、用户信息、昵称（只显示昵称，不显示 UID）
    source.py            抖音来源（端口实现）
  delivery/              投递
    queue.py / worker.py / sender.py / health.py / ports.py
                         发送队列（SQLite）、按目标限速、失败重试、文本拆分、平台适配
  app/                   应用装配
    service.py           MoverService：把上面这些接起来，对界面 / 命令提供业务方法
    api.py               register_api：把 MoverService 方法注册成 AstrBot 页面接口
    config.py            rules.json / targets.json / templates.json / settings.json 读写（原子写入）
    pipeline.py / dedupe.py / pending.py / activity.py / logs.py / notify.py / alert_gate.py / ports.py
  migrate.py             1.x 旧数据 → 2.0 数据（幂等、不覆盖、带转换报告）
  store.py               SQLite（state.db）：发送任务、去重、搬运记录、日志等
ui/                      界面源码（Vue 3 + Vite，无第三方 UI 库）
  src/pages/             首页 / 转发规则 / 消息模板 / 记录 / 设置
  src/components/        外壳、抽屉、资源选择器、模板积木、图标等
  mock/server.py         本地预览（假数据 / 空数据，字段与 docs/API-v2.md 一致）
views/status/            界面构建产物（由 ui 的 npm run build 输出）
```

依赖方向：`app` → `core` / `douyin` / `delivery`；`core` 不依赖其它层；`douyin`、`delivery` 只依赖 `core` 与各自端口。

## 3. 一条消息怎么走

1. `douyin/receiver.py` 收到推送帧 → `converter.py` 归一化成 `IncomingMessage`。
2. 去重（`app/dedupe.py`，按消息 id 的稳定键）。
3. 规则匹配（`core/router.py`）：普通规则按顺序全部匹配（一条消息可命中多条），都没命中时才看兜底规则。
4. 目标解析：规则的每个目标引用（`target_id` + `template_id`）解析成实际发送目标；
   草稿目标、已停用目标、平台不可用的目标不会发出去。
5. 渲染（`core/templates.py`）：按该目标选的模板渲染成 `RenderedMessage`（空内容则跳过）。
6. 投递（`delivery/worker.py` + `queue.py`）：写入 SQLite 队列，按限速发送；超过字数上限按换行拆成多条，不截断。
7. 失败按设置重试（最多尝试 N 次，含首次，配 N−1 个等待间隔）；仍失败进入待处理事项，可在界面重试或忽略。
8. 全部目标都失败才告警；告警走 `context.send_message(告警会话, MessageChain)`。

断线重连后的补拉（`douyin/sync.py`）只写入记录并写明原因，不进入上面的转发流程。

## 4. 数据文件

数据目录：`data/plugin_data/douyin_dm_mover/`（由 AstrBot 数据目录决定，插件更新不丢）。

| 文件 | 内容 |
|------|------|
| `rules.json` | `{"version": 1, "routes": [...]}`；目标是资源引用 `{"target_id", "template_id"}` |
| `targets.json` | 目标资源（平台 + 类型 + 编号 + 显示名 + 默认模板 + 启停 / 草稿） |
| `templates.json` | 用户模板（内置默认模板不落盘，永远可用） |
| `settings.json` | 只保存改过的设置项，其余用 `core/defaults.py` 的默认值 |
| `state.db` | 发送任务、去重键、搬运记录、运行日志等 |
| `session.json`、`device.json` 等 | 抖音登录态与设备信息 |
| `migration_report.json` | 最近一次旧数据转换报告（含备份文件名） |

- 所有 JSON 文件原子写入（先写临时文件再改名）；文件损坏时改名为 `<文件名>.broken-<时间>` 留证，再用默认值继续。
- 保存前校验（`core/validate.py` / `core/templates.py`），不通过不写盘并返回中文问题列表。

## 5. 接口

界面通过 AstrBot 页面桥调用 `douyin_mover/...` 下的接口（全部在 `app/api.py` 注册）。
请求体、返回结构、错误码见 [`docs/API-v2.md`](docs/API-v2.md)。约定：

- 成功 `{ ok: true, ... }`；失败 `{ ok: false, detail: "中文原因", issues: [...] }`，需要定位时另带 `errors: [{path, code, message}]`。
- 规则相关：`rules`（读 / 整体保存兼容）、`rules/save`、`rules/delete`、`rules/reorder`、`rules/test`。
- 界面文案不出现工程术语；账号只显示昵称；`aiocqhttp:GroupMessage:123` 显示为「NapCat（QQ）群 123」。

## 6. 从 1.x 升级

- 启动时若 AstrBot 插件配置里有非默认值（旧版配置），自动调用 `migrate.py` 转换：
  旧规则内嵌目标 → 目标资源；旧模板 → 新流式积木模板；旧模板卡 → 规则目标的模板引用；
  旧设置里能一一对应的项 → `settings.json`。
- 只补缺失文件，不覆盖已有 2.0 数据；转换前把旧数据快照备份到 `migration_backup_<时间>.json`；对应不上的写进报告。
- 旧版 `data/dyf/` 里的登录态会复制到新数据目录（新目录没有同名文件时）。
- 插件配置页（`_conf_schema.json`）在 2.0 只有一条提示，所有设置都在「搬运控制台」里。

## 7. 界面设计要点

- 定位「带少量配置的工作台式运维面板」：5 个一级页面（首页 / 转发规则 / 消息模板 / 记录 / 设置），
  顶栏品牌 + 导航 + 右侧全局状态芯片（点开「账号与连接」抽屉）+ 主题切换。
- 流程优先、配置渐进披露（常用项直接可见，「更多条件」折叠）；所有状态可解释（每个数字、每个错误都能对上原因）。
- 未登录时规则 / 模板可查看，修改类操作拉起扫码登录。
- 无第三方前端依赖（仅 vue + vite）；排序用上/下箭头按钮。
- 颜色对比度、手机 390 宽度不溢出是验收项；本地预览（`ui/mock/server.py`）用于不启动 AstrBot 时检查界面。

## 8. 测试

- `tests/test_v2_*.py`：核心（模型 / 路由 / 模板 / 校验）、抖音适配（转换 / 协议 / 补拉 / 媒体）、投递（队列 / 重试 / 拆分）、
  控制面（配置读写 / 接口 / 命令 / 迁移）、可靠性（去重 / 限流 / 待处理 / 告警）、界面各步验收。
- `tests/helpers.py` 提供最小 `astrbot.*` 桩与 `FakeContext`，不需要真实 AstrBot 环境。
- CI：`ruff check`、`compileall`、`pytest`、`ui` 的 `npm ci && npm run build`。

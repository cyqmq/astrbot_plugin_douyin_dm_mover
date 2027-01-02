# Changelog

本项目所有值得记录的变更都记录在此文件。格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [2.0.0] - 2027-01-02

2.0 是整体重写：后端（`douyin_mover/`）、界面（`ui/` → `views/status/`）全部重来，旧代码（`dyf_core/`、`dyf_gateway/`、`web/`、`dyf_config.py`）已删除。
第一次启动会自动把 1.x 的规则、模板和设置转换成 2.0 数据（不覆盖已有数据，带转换报告与备份）。

### Added
- **新界面「搬运控制台」**（Vue 3 + Vite，无第三方 UI 库）：5 个一级页面（首页 / 转发规则 / 消息模板 / 记录 / 设置），
  顶栏品牌 + 导航 + 右侧全局状态芯片（点开「账号与连接」抽屉）+ 主题切换；浅色 / 深色主题，手机宽度不溢出。
  - **首页**：搬运流水线（抖音账号 → 转发规则 → QQ 目标）、失败提示条、今日 / 总计指标（口径严格对得上）、最近搬运、最近发私信的人、三步引导。
  - **转发规则**：规则卡片按顺序排列（上移 / 下移；兜底固定最后，不能移动也不能被越过），每张卡片显示序号、规则名、启停开关、来源摘要、
    消息类型、关键词、目标（显示名 + 平台·类型·编号）与模板；操作有编辑 / 复制 / 删除（先确认并说明影响范围）/ 发测试消息（先确认）。
    新建 / 编辑抽屉分四段：基本信息、匹配来源（全部 / 仅私聊 / 仅群聊 / 指定好友或群 + 类型多选 + 关键词包含 / 排除）、
    多目标 + 每个目标单独选模板、实时效果预览 + 内联校验；底部「取消 / 保存并生效 / 保存并测试发送」；改了没保存关闭会二次确认。
    **资源选择器**：选来源（最近使用 / 抖音好友 / 抖音群聊）或选目标（先选平台，再选最近使用 / QQ 群 / QQ 私聊），
    输入停顿约 0.2 秒自动搜索，显示状态徽章、短编号 + 一键复制完整编号、被几条规则使用；支持多选、手动填写 ID、超过 50 项分页、刷新。
    未登录时规则列表只读，点新建 / 编辑 / 复制 / 删除 / 启停 / 调顺序 / 发测试消息都会拉起扫码登录。
  - **消息模板**：三栏积木编辑（模板列表 + 模板库 / 积木编辑 + 占位符 / QQ 气泡预览 + 校验结果），
    支持「QQ 官方机器人」校验模式（每条消息最多 1 个图片/视频，被官方目标使用的模板固定按官方校验）、保存前校验、另存为新模板、恢复上次保存、删除确认。
  - **记录**：搬运记录（按收到 / 已送达 / 发送失败 / 媒体失败 / 跳过等筛选，可搜索、复制、导出）、运行日志（级别筛选、搜索、复制、清空）、
    待处理事项（立即重试 / 忽略 / 批量重试与重新拉取）。
  - **设置**：账号卡、限速、去重、失败重试（最多尝试几次 + 每次等待间隔）、断线补拉、消息字数与媒体分批、日志级别、告警通知会话（可发测试告警）、高级（重新转换旧数据等）。
- **2.0 后端**（`douyin_mover/`）：
  - 规则：来源支持「整类」（所有私聊 / 所有群聊）与具体好友 / 群；关键词包含 / 排除（每个最多 30 字、每边最多 10 个，只看正文 / 标题 / 链接，不区分大小写）；
    **兜底规则只能有一条**，自动排在最后；单条保存（`rules/save`）只校验这一条，失败返回带定位的问题列表 `errors: [{path, code, message}]`。
  - 目标资源独立管理：可被多条规则引用、单独发测试消息、设默认模板；草稿目标不能被规则引用；QQ 官方机器人只能发群聊。
  - 模板恢复为新的流式积木模型（纵向容器 + 行容器 + 语义积木 + `${...}` 占位符），内置默认模板 + 3 个预设，旧模板经转换层迁移并写报告。
  - 投递：SQLite 持久化队列（`state.db`）、按目标限速、失败重试（最多尝试 N 次含首次，配 N−1 个等待间隔）、
    超过字数上限按换行拆成多条发送（不截断）、媒体下载失败单独记录并可重新拉取。
  - 断线补拉只记录、不转发；告警走 `context.send_message(告警会话, MessageChain)`；所有状态都能在界面上对上原因。
  - 接口全部在 `docs/API-v2.md` 写明；`_conf_schema.json` 精简为一条提示（所有设置都在控制台里）。
- 新增测试 `tests/test_v2_*.py`（核心 / 抖音适配 / 投递 / 控制面 / 可靠性 / 界面各步验收 / 发布检查）与本地预览服务器 `ui/mock/server.py`（假数据 8765 / 空数据 8766）。

### Changed
- `metadata.yaml` 版本升至 `2.0.0`；依赖精简为 `websocket-client>=1.6.0`、`ecdsa>=0.18.0`。
- 聊天命令调整为 `/dyf status|login|code|logout|reconnect|test|recover`（不再有 `uid` / `mfa` 命令；验证码用 `/dyf code`）。
- 登录：扫码登录 + 手机二次验证（验证码在界面上填或 `/dyf code`），不再有 `gateway_mode` / `login_backend` / `mfa_mode` 等配置项。
- `DESIGN.md` 重写为 2.0 架构说明；`README.md`、`LICENSE` 例外声明、`.astrbot-plugin/i18n/*`、CI（`compileall` 目标）同步 2.0。

### Removed
- 删除旧版代码：`dyf_core/`、`dyf_gateway/`、`web/`、`dyf_config.py`、旧版 `PLAN.md` 与对应的旧测试文件（13 个）；
  `tests/helpers.py` 精简为只保留 `astrbot.*` 测试桩与 `FakeContext`。
- 旧版 `_conf_schema.json` 的 58 个配置项不再使用（升级用户的旧配置只用于首次自动转换）。

## [1.56.0] - 2027-01-01

### Changed
- **Web 配置台第二次重写：信息架构彻底换掉，不再用「侧栏 + 10 个页面」**：
  - 5 个顶级页面：**首页 / 转发规则 / 消息模板 / 记录 / 设置**。外壳改为吸顶顶栏（品牌 + 胶囊导航 + 接收状态胶囊 + 主题 + 头像），窄屏（≤768px）用底部固定 5 项导航。
  - **首页**：渐变 Hero + 3 节点「搬运流水线」（抖音账号 → 转发规则 → QQ 目标）+ 失败提示条 + 4 格指标条 + 最近搬运 / 最近发私信的人。
  - **转发规则**：合并原转发规则 / QQ 目标 / 抖音好友 / 抖音群聊 为子标签；规则列表改成句意化卡片（「当 阿明 发来 视频卡片 → 转发到 NapCat · 群聊 · 123」），编辑改为右侧抽屉；目标改动同步规则引用、删规则重映射模板卡 `routeIndex`；沿用 `scheduleLiveSave()` 自动保存。
  - **消息模板**：三栏（模板列表 / 积木编辑 / 手机预览）；类型切换改为彩色下拉，同行/拆行、拖拽并排、校验、600ms 防抖保存逻辑保持不变。
  - **记录**：合并原接收状态 / 消息记录 / 运行日志 / 最近私信 为子标签；搬运记录带 成功/失败 计数筛选与搜索；接收状态含状态横幅、4 格指标、断线补拉、接收设置、最近接收日志与「立即补拉」；运行日志带级别筛选、搜索、复制、清空。
  - **设置**：账号卡 + 外观与显示（主题、浮动日志、高级目标卡）+ 分组配置 + 底部统一保存条（脏检查）；`CONFIG_GROUPS` 吸收原限流与过滤项。
  - 新设计系统 `style.css` 整体重写（墨色主按钮、抖音红/QQ 蓝点缀、浅/深主题令牌、圆角 20px、`.topbar/.hero/.pipeline/.stat-row/.rule-card/.drawer/.tpl-layout/.phone/.log-view/.savebar` 等）；删除旧页面组件 `ReceiverTab/MonitorTab/LogsTab/RoutesTab/CardsTab/FriendsTab/GroupsTab/PolicyTab`。
  - `metadata.yaml` 版本升至 `1.56.0`；`README.md` / `DESIGN.md` / 桌面 UI 说明同步 5 页布局。

## [1.55.0] - 2027-01-01

### Changed
- **Web 配置台整体重写（布局、文案、页面结构全部推倒重来）**：
  - 外壳改为浅色卡片风：左侧分组导航（常用 / 设置 / 账号数据：首页、接收状态、消息记录、运行日志、转发规则、消息模板、限流与过滤、系统设置、抖音好友、抖音群聊）+ 顶栏（标题副标题、登录态与接收态芯片、自动刷新、刷新、主题切换）；窄屏（≤768px）折叠为顶部横向导航，侧栏底部收为账号头像。
  - 全部文案改为通俗中文：去掉「总帧数 / 已解码 / 游标 / 网关模式 / 登录后端 / MFA / pbbp2 / LZ4 / QoS2 / Desktop Frontier / cmd=203/301」等工程术语；登录账号显示昵称（`GET profile`），不显示 UID 数字串；搬运记录/路由目标把 `aiocqhttp:GroupMessage:123` 这类内部标识转成「NapCat（QQ） 群 123」。
  - 登录弹窗重做：已登录显示「已登录」勾选与昵称，不再常驻短信验证码框；只有后端确实在等待二次验证（`status.mfa_waiting` 为真）时才出现验证码输入，并显示掩码手机号（`mfa_mobile`）。
  - 首页（`HomeTab`）全新：状态 Hero + 4 张指标卡（登录账号 / 消息接收 / 转发规则 / 搬运记录）+ 最近搬运 / 最近发私信的人，替代旧「搬运链路」。
  - 转发规则页去掉 Vue Flow 拓扑图，改为「转发规则 / 来源 / 目标」三标签表单；保留 `scheduleLiveSave()` 自动保存与目标卡同步逻辑。
  - 消息模板页沿用线性积木编辑（同类同行/拆行、拖拽排序、校验、实时预览），换用三栏卡片布局（模板列表 / 积木编辑 / QQ 预览），去掉「导出 JSON」等低频入口。
  - 设置页只保留用户看得懂的项（外观与显示：主题、浮动日志、高级目标卡；消息接收 / 转发内容 / 默认目标与发送者过滤 / 运行）；`gateway_mode`、`login_backend`、`mfa_mode`、`device_id`、`self_uid`、Cookie 等工程配置不再展示，但后端 schema 与配置键保持不变。
  - 策略页独立渲染分组配置（限流 / 去重 / 重试 / 过滤 / 告警），不再经 `ConfigTab` 中转。
  - 删除旧前端组件与依赖文件：`Sidebar/MobileNav`、`flow/*`、`grid/*`、`blocks/*`、`cards/test/*`、`cards/MessageComposer|PhonePreview|PlaceholderLibrary|blockTypes`、`tabs/CardsTestTab|ConfigTab|OverviewTab`、`composables/useBlocks|useMediaQuery`（`@vue-flow/*`、`gridstack`、`vue-draggable-plus` 仍留在 `package.json` 但不再打包）。
  - 新设计系统 `style.css` 重写（浅/深色变量、`.side/.topbar/.card/.btn/.seg/.list/.log-view/.tpl-layout/.modal` 等类）。

### Added
- 后端登录态新增二次验证等待标记：`CodeWaiter.waiting/mobile`、`Gateway.mfa_waiting/mfa_mobile`，`GET douyin_dm_mover/status` 返回 `mfa_waiting` 与 `mfa_mobile`（验证码等待期间才为真）。
- 单测 `test_code_waiter_waiting_flag`；`test_dashboard` 断言 status 含新键。
- `metadata.yaml` 版本升至 `1.55.0`；`README.md` / `DESIGN.md` / 桌面 UI 说明同步新控制台。

## [1.54.0] - 2027-01-01

### Added
- **模板卡积木支持「卡片左右拼装成一行」**：同类积木（文本/描述，或按钮）可并排放在同一行。
  - 编辑器按行分组展示：同一行的卡片在列表中左右并排（`.ce-row`），不再只是纵向堆叠。
  - 添加同类积木自动并入相邻行；拖拽卡片到同类卡片旁边自动并排（`onDrop` 自动定行）；行内提供「同行 / 拆行」操作；复制文本积木到原行。
  - 预览与线上同源：同一行文本以空格拼成一行，同一行按钮横向等宽排列（`.btn-row`）。
- **后端 `message_builder` 同 y 行内文本合并**：`_merge_inline_rows` 把同一 `y` 的连续扁平 `text/desc` 积木以空格拼接为一行后渲染，
  QQ 转发与预览一致；同 `y` 按钮仍由 `_button_ys/_button_groups` 合并为 ActionRow（每行 ≤5）。
  新增单测 `test_render_blocks_merges_same_row_inline_text` / `test_render_blocks_same_row_buttons_not_merged_into_text`。

### Changed
- `kindInfo.assignOrder` / `rowInfo` 泛化为「同类同行」（按钮组或 text/desc 组）；`validateOrder` 与 `orderOnlyIssues` 增加按钮每行 ≤5。
- 积木库提示更新为拼装说明；行内标记统一显示「同行 x/n」。

## [1.53.0] - 2027-01-01

### Added
- **模板卡积木支持「按钮同行」（QQ 一行多按钮）**：线性积木编辑器中按钮积木新增「同行 / 拆行」操作，
  同一行按钮以相同 `y`（`x` 递增）写回后端，由 `message_builder._button_ys/_button_groups` 合并为一行 ActionRow（每行最多 5 个，前端与后端校验一致）。
  编辑器行内显示「同行 x/n」标记；实时预览以 `.btn-row` 横向等宽排列按钮，与线上渲染对齐。
  旧数据中同 `y` 的按钮（历史网格布局）加载后自动识别为一行；拆行只拆分当前及之后同排按钮，行内上移/下移保持同排。
- **积木库新增占位符预设「信息行（来源·昵称·时间）」**：`{source} · {peer_name} · {time}` 单个文本积木即输出一行多信息
  （QQ 消息为纯文本流，同一行的多个信息写在同一个文本积木内；不支持多列/嵌套排版）。积木库提示同步说明。

### Changed
- `kindInfo.assignOrder` 取代原「每块独占一行」的顺序写回：保留连续按钮同 `y` 的分组，普通积木仍独占一行；
  `normalizeBlocks` 改为按旧 `(y, x)` 排序后保留按钮同行分组。
- 新增/复制按钮积木默认独占一行（不会误并入相邻按钮行）。

## [1.52.0] - 2027-01-01

### Changed
- **模板卡编辑页重做（线性积木编辑 + 常驻实时预览）**：替换原 A/B/C/D 四区几何装配画布。
  左栏模板列表、中栏按顺序排列的积木行（行内直接编辑文本/地址/按钮颜色/间距，支持拖拽排序、上移下移、复制、删除、类型切换）与分类积木库（含 7 个占位符预设），
  右栏模板属性（名称、渲染方式、保存/导出/删除）与实时聊天预览（可切换示例值/占位符）。
  新增 `components/cards/kindInfo.js` 统一扁平积木元数据与校验；保存前自动重写 `x=0, y=index*44` 保持后端渲染顺序，
  并即时拦截「视频最多 1 个且只能在首/末位」「按钮最多 5 个且位于所有积木之后」。
  旧 `TestRegionA/B/C/D`、`CardsTab`、GridStack 组件保留为未挂载的历史文件。
- **路由配置页重做（表单化编辑 + 只读拓扑总览）**：默认「路由编辑」为列表 + 表单模式（匹配类型、好友/群聊来源、目标与模板卡、本路由模板卡管理），
  新增「来源与目标」模式统一管理来源卡与简单/高级目标卡（含引用同步清理），「拓扑总览」模式以只读 Vue Flow 展示来源 → 路由 → 目标/模板卡关系（可平移缩放，不可连线/拖拽/删除）。
  路由换位/删除时同步重映射模板卡的 `routeIndex`；改动仍经 `scheduleLiveSave()` 静默自动保存，数据模型与后端接口不变。
- 侧栏页面副标题更新；`TopologyFlow` 增加 `readonly` 属性与只读样式，`SourceNode` 支持只读展示。

### Fixed
- 拓扑页删除/换位路由后 `templateCards.routeIndex` 未跟随更新导致模板卡归属错乱的问题（表单编辑与只读总览均使用重映射后的归属）。

### Docs
- `README.md` / `DESIGN.md` 同步新编辑器说明；`metadata.yaml` 版本升至 `1.52.0`。

## [1.51.1] - 2027-01-01

### Fixed
- **`_conf_schema.json` 校验失败（缺少必需的 `items` 字段）**：`sources` 为 `type: "object"` 但未声明 `items`，
  导致 AstrBot 插件更新/配置表单校验不通过。现为 `sources` 及其嵌套的 `douyin` / `types` 补齐 `items` 子 Schema
  （`enabled` 与 6 个消息类型开关），并新增 `tests/test_schema.py` 递归校验所有 `object` 项必须带非空 `items`。

## [1.51.0] - 2027-01-01

### Added
- **Desktop Frontier 接收协议（移植 `zhinjs/douyin-im`，MIT）**：新增 `dyf_gateway/douyin/frontier.py`
  （Desktop 身份与 Frontier URL、LZ4 帧解压、QoS ACK、游标控制帧 16/32 与 QoS2 去重、`push_from_response` 500/503/504、
  `message_raw` 转换、`FrontierReceiver` 阻塞式接收器与指数退避重连、`receiver_status_view` 状态视图）、
  `dyf_gateway/douyin/im_http.py`（`ImHttpClient`：`cmd=203 /v2/message/get_by_user_init`、
  `cmd=301 /v1/message/get_by_conversation`、`cmd=2006 /v1/conversation/list`）、
  `dyf_gateway/douyin/frontier_sync.py`（`FrontierInboxSync`：首次 seed、重连补拉、checkpoint 持久化、十进制字符串比较）。
  `dyf_gateway/douyin/vendored/proto.py` 新增 Frame/ACK/Request/Response 编解码与 LZ4 block 解压。
- **断线补拉（历史批不转发）**：重连后按 checkpoint 补拉遗漏历史，经独立 `on_history_batch` 回调交付，
  不进入实时路由转发；`gateway.py` / `worker.py` / `subprocess_gateway.py` 接入 `receiver_status` 与 `trigger_recovery()`。
- **Frontier 配置项 6 个**：`frontier_recover_enabled`、`frontier_recover_conversations`、`frontier_recover_messages`、
  `frontier_http_timeout`、`frontier_cursor_persist`、`frontier_heartbeat_seconds`（`_conf_schema.json` + `tests/test_schema.py`）。
- **Dashboard API**：新增 `GET douyin_dm_mover/receiver`、`POST douyin_dm_mover/recovery`；`status` 保留旧字段并新增
  `receiver`、`receiver_protocol`、`receiver_state`、`receiver_connected`、`recovery`（`tests/test_dashboard.py` 同步为 30 个唯一路由）。
- **控制台 UI 全面重写**：深色侧栏 + 分组导航（工作台/配置/数据）+ 顶栏状态芯片 + 浅/深色主题切换 + 移动端底部导航与「更多」抽屉；
  新增「接收通道」页（连接状态、帧/ACK/去重指标、游标、补拉统计、配置摘要、接收链路日志、立即补拉）；
  重写总览、路由拓扑、监控、日志、好友、群聊、设置、登录面板与配置表单；保留模板卡 A/B/C/D 积木编辑与 Vue Flow 拓扑逻辑。
- **测试**：新增 `tests/test_frontier.py`（帧/ACK/LZ4/游标/HTTP 编解码/补拉同步/转换透传），全量 `296 passed`。

### Changed
- **接收端切换**：`dyf_gateway/douyin/vendored/receiver.py` 改为 `FrontierReceiver as DouyinReceiver` 兼容导出，
  保留旧构造/回调契约（`on_raw_message` / `on_status` / `on_frame` / `auto_reconnect`）；旧 Web 端点下线。
- **转换层透传**：`message_raw` / `peer.resolve_conv` / `converter` 透传真实 `conversation_type`、`conversation_short_id`、
  `server_message_id`、消息索引、`ext`、`property_list`、`reference_info`，保留旧正则兜底；content 兼容 dict / JSON 字符串 / bytes。
- **登录态失效检测**：Frontier 关闭回调的 `status_code=` 解析后交给 `AuthFailureDetector`。
- **补拉不阻塞实时接收**：`FrontierInboxSync` 网络请求不持锁，锁只在读写 checkpoint/stats 时短暂获取；补拉后同步 `seeded` 状态。
- **状态视图**：`receiver_status_view` 补充 `opened` 字段；设备 query 的 `os_version`/`device_type`/`channel` 更贴近 Desktop 原生值。
- `metadata.yaml` 版本升至 `1.51.0`；`README.md` / `DESIGN.md` / `LICENSE` 同步协议移植说明与 zhin-im MIT 归属。

## [1.50.0] - 2027-01-01

### Added
- **测试体系与 CI**：新增 `tests/`（`tests/helpers.py` 最小 astrbot 桩 + `FakeContext`/`FakeGateway`/`make_msg`/`make_config`，`conftest.py` 夹具）与 `.github/workflows/ci.yml`（`ruff check`、`compileall`、`pytest`、`web` 的 `npm ci` + `npm run build`）。
- **发送者黑白名单**：`senders_blacklist` / `senders_whitelist`（逗号分隔 uid，匹配 `sender_id` 或 `peer_id`；黑名单命中丢弃，白名单非空时仅放行名单内）。
- **schema 补全 12 键**：`sources`、`dedup_enabled`、`dedup_window_seconds`、`rate_limit_global_enabled`、`rate_limit_global_max_per_min`、`rate_limit_sender_enabled`、`rate_limit_sender_max_per_min`、`keyword_filters`、`require_peer`、`senders_blacklist`、`senders_whitelist`、`template_cards` 写入 `_conf_schema.json`。
- **`ForwardManager.handle` 流水线化 + `DeliveryReport`**：准入判定（outgoing/source_disabled/type_disabled/peer_unknown/keyword_filter/sender_blacklist/sender_whitelist）→ 去重（`deduped`）→ 限流（`rate_limited`）→ 路由（`no_route`）→ 构建/投递 → 记账/重试/告警；返回 `DeliveryReport`（`dropped_reason`、`ok_count`、`fail_count`、`fail_errors`、`targets`），丢弃原因显式化。
- **重试配方与尝试次数持久化**：失败缓存条目保存投递配方 `payload`（`{"version":1,"items":[{"kind":"template","tpl":...,"skip":n} | {"kind":"default","card_image":bool,"media":[...],"with_text":bool,"skip":n}]}`）与 `attempts`；`RetryManager` 按配方重建（保留模板卡替换、卡片图重渲染、媒体分批），超 `retry_max_attempts` 丢弃；旧条目无 `payload` 回退 `build_chain` 整体重建。
- **控制台后端拆分**：`dyf_core/dashboard.py` 拆分为 façade + `dyf_core/dashboard_parts/`（helpers 纯函数 + Core/Config/Templates/Account/Targets 领域 mixin），`DashboardApi` 导入路径与 Web API 路由不变。
- **文档同步**：`README.md` 重写、`DESIGN.md` 更新至 1.50.0 现状（新增控制面与测试章节）。

### Changed
- **版本号单一来源**：`main.py` 的 `@register` 版本号改为读取 `metadata.yaml`（`_PLUGIN_VERSION`），不再手写。
- **元数据与依赖对齐**：`metadata.yaml` 版本升至 `1.50.0`，`pip_install` 与 `requirements.txt` 依赖列表对齐。

### Fixed
- **版本号漂移**：修复 `metadata.yaml`（1.49.0）与 `main.py`（0.13.0）版本不一致。
- **schema 缺键**：修复 `forward_manager` 读取但 `_conf_schema.json` 缺失配置键的问题。
- **重试丢失语义与尝试次数清零**：修复重试重建丢失模板卡替换、卡片图、媒体分批语义，以及 `attempts` 仅内存态、重启清零的问题。
- **缓存落盘静默吞异常**：失败缓存改为 `tmp + os.replace` 原子写盘；读取损坏、写入失败记录 `logger.warning`，不再静默 `pass`。

### Tests
- 新增转换器分类、路由匹配/迁移、去重键优先级、目标归一化、模板渲染/校验、转发编排（多目标/模板卡/分批/全失败告警）、缓存与重试配方、Dashboard API 等 pytest 用例；CI 执行 ruff、compileall、pytest 与前端构建。

## [1.49.0] - 2026-11-16

### Added
- **按钮卡 `style` 预设色（需求：`[[button:label|url|style]]` 第三段）**：按钮/链接积木可选 `style`（`primary`/`default`/`success`/`danger`），控制 AstrBot 富媒体按钮预设色。
  - 语法 `[[button:label|url|style]]`：`_markdown_chain_only` 解析第三段 → `Button.Style[STYLE.upper()]`；缺省/非法 → `PRIMARY`（旧语法 `[[button:label|url]]` 不变）。
  - 扁平卡 `button`/`link`：`_render_flat_block` 输出第三段；`model.BUTTON_STYLES` 白名单，`validate_block` 非法 style 报错（缺省合法）。
  - 前端：按钮卡属性面板加「按钮颜色」下拉（4 预设）；`renderBlocks` 同步输出第三段，预览 `mdToHtml` 映射 `.btn--primary/default/success/danger` 四色（`pv-bubble`）。

### Notes
- 使用 AstrBot `Button.Style` 预设枚举而非任意 hex：富媒体按钮仅支持预设色，任意色值会被忽略/报错。按钮每行 ≤5 规则不变。

## [1.48.1] - 2026-11-16

### Fixed
- 模板卡节点内编辑模板序列 / 启停（`addTpl`/`toggleEnabled`/`moveTpl`/`delTpl`）未触发生成实时保存：`TopologyFlow` 的保存 watch 监听键补 `tc: store.templateCards`（此前仅 routes/customSources/targetList/advancedTargets），模板卡改动现在与其他对象一样自动保存。

## [1.48.0] - 2026-11-16

### Changed
- **模板卡改独立实体节点（需求 5.1 步骤 C）**：`store.templateCards` 渲染 `tcard|{id}` 节点（`data.card`），链路 `route|ri → tcard|{id} → tgt|{ti}`：
  - `route|ri → tcard|{id}` 写 `card.routeIndex = ri`（实体归属路由）；`tcard|{id} → tgt|{ti}` 写 `route.targets` + `route.tgt_cards[umo] = card.id`（一模多目标 = 多目标指向同一 id）
  - 删除实体清所有 `route.tgt_cards[umo]` 引用（目标回归直连）；删路由→模板卡边断归属（实体保留）；删模板卡→目标边清 `tgt_cards[umo]` + `targets`
  - `TemplateCardNode` 实体化（显示归属路由、enabled 开关、模板序列上移/下移/移除、位置持久化 `card.pos`）

### Added
- 工具条「+ 添加模板卡」入口（新增实体，用户连路由归属）；路由卡「模板卡」按钮保留（新增并归属该路由，该路由已有 `tgt_cards` 映射时隐藏）；布局计数显示模板卡数。

### Notes
- 目标边起点判定按 `route.tgt_cards[umo]` 映射到的启用实体（`card.enabled`）→ 从模板卡 source 连，否则路由直连；与后端 `1.47.0` `_route_tcard` 语义一致。

## [1.47.0] - 2026-11-16

### Changed
- **转发切换连接级模板卡（需求 5.1 步骤 B）**：`forward_manager.handle` 对每个 `(route, target)` 经 `_route_tcard(route, target)` 取连接级模板卡——`route.tgt_cards[target]` → `router.template_cards[id]` 实体（`enabled` 且 `templates` 非空）→ `_template_chains(tc, msg)`；无映射/未启用/空模板 → 该目标直连（现有 `build_chain`）。
- **`_template_chains` 签名改实体**：入参为模板卡实体 `{enabled, templates}`（非 `Route`），语义内聚（与路由表解析/迁移同源）。

### Removed
- **废弃 `Route.template_card`**：字段与 `RouteResolver.__init__` 解析段删除（路由级配置仅作迁移源，`_migrate_tgt_cards` 幂等生成 `tgt_cards` 后不再读取）；转发链路统一走 `tgt_cards`。

## [1.46.1] - 2026-11-16

### Fixed
- **`loadConfig` 加载 `template_cards`**：`store.templateCards = d.config.template_cards || []`（此前仅 `scheduleLiveSave` 保存载荷含 `template_cards`，加载未填充——页面刷新后 `store.templateCards` 空）。迁移落盘链路完整：后端 `_migrate_tgt_cards` 写 config 内存 → `scheduleLiveSave`（含 `template_cards` + routes 含 `tgt_cards`）落盘 → 重启后端读到 → 迁移跳过（已有映射）。

## [1.46.0] - 2026-11-16

### Added
- **连接级模板卡数据结构（需求 5.1 步骤 A）**：独立模板卡实体表 `template_cards`（`[{id, enabled, templates:[模板名]}]`）+ 路由-目标映射 `route.tgt_cards = {[umo]: tcard_id}`（缺项=该目标直连）。
  - 前端：`store.templateCards`；`scheduleLiveSave` 保存载荷加 `template_cards`。
  - 后端：`Route.tgt_cards`（防御解析：非 dict / 引用的 tcard_id 不在 `template_cards` → 该目标直连）；`RouteResolver` 读 `config.template_cards`（`self.template_cards` 实体表）；`ForwardManager`/`dashboard config_set` 重建 router 传 `template_cards`。
- **迁移（幂等，写回 config）**：`_migrate_tgt_cards(config)`——旧路由级 `route.template_card`（`{enabled, templates 非空}`）且无 `tgt_cards` → 生成一个实体（新 id），该路由全部 `targets` 的 `tgt_cards[umo]=新 id`（「一个模板卡连多目标」）；已有 `tgt_cards` 不重复生成。`template_card` 保留（转发仍读它，步骤 B 切 `tgt_cards` 后再删）。

### Notes
- 本步不切转发（`handle` 仍读 `route.template_card`）；连接级 `tgt_cards` 解析/迁移已就绪，转发切换留步骤 B。

## [1.45.1] - 2026-11-16

### Fixed
- **模板卡节点下拉刷新**：`loadTemplateOptions` 异步拉取完成后加 `build()` 重建——页面加载时已持久化的模板卡节点在 `build()`（templateOptions 仍空）已渲染，`data.templates` 指向空；拉取完成后重建使已渲染节点下拉选项生效（无需手动 addTC/连接触发）。

## [1.45.0] - 2026-11-16

### Added
- **模板卡节点（`flow/TemplateCardNode.vue` 新建，需求 5.1 UI）**：路由卡新增「模板卡」按钮（`addTC`）→ 路由右侧渲染模板卡节点（`route.templateCard = {enabled, templates:[模板名]}`）；左 `Handle target` 接路由（启用）、右 `Handle source` 接目标（模板卡替换发送）；顶部 `enabled` 开关（关闭=直连）；模板序列列表——从已保存模板（`templates/get`，`templateOptions` 拉取）下拉添加 + 上移/下移/移除，写回 `route.templateCard`；空序列且 `enabled=false` → 未配置（直连，与后端防御解析一致）。
- **拓扑接入**：`TopologyFlow` 节点类型 `template-card` + 模板插槽；`onConnect` 加 `route|→tcard|`（启用）+ `tcard|→tgt|`（写 `route.targets`）；`onEdgesChange` 加 `tcard`（清 targets）/`r2tc`（禁用）；`buildEdges` 模板卡启用时画 `e|r2tc|` + 目标边起点从模板卡 source 连（`e|tcard|`），否则原 `route|→tgt|`；`onDragStop` `tcard` 位置持久化（`r.tcardPos`）。

### Notes
- `route.templateCard` 新字段：现有路由无该字段 → 模板卡节点不渲染、后端解析 `template_card` None → 直连（兼容既有配置）。

## [1.44.1] - 2026-11-16

### Fixed
- **`_template_chains` 按模板 msg_type 分派（需求 4 媒体发送）**：原仅 `render_blocks(markdown=True)`→Plain，视频/图片积木被当 Plain 字面量（`[[video:…]]`/`![alt](url)` 不解析）。改为复用 `build_chain` 模板分支：`media`→`_media_chain_from_blocks`（Image/Video 组件链，msg_type:7 富媒体）；`markdown`→`_chains_from_markdown`（解析 `[[video:…]]`→Video、按钮→ActionRow，`_video_first`+`_button_ys(tpl,None)`）；`auto`→沿用 `markdown_enabled`；plain→Plain。模板缺失/空跳过+告警保持。

## [1.44.0] - 2026-11-16

### Added
- **模板卡替换发送（需求 5.1 启用）**：`handle` 对每个 `(route, target)`——路由启用 `template_card`（`enabled` 且 `templates` 非空）→ `_template_chains` 逐模板按 name 查 `config.templates` → `render_blocks(blocks, _context(msg))`（真实上下文替换 `{title}`/`{desc}` 等）→ `MessageChain([Plain])` → `sender.send`；模板缺失/空 → 跳过+告警（不中断其他模板）；否则走现有 `build_chain` 批次（含 `if not ok: break` 语义不变）。`_send_one` 提取统一统计（成功/失败/入缓存），B023 默认参数绑定。

### Fixed
- **`enabled=False` 直连**：`handle` 判断 `tc.get("enabled")`——`enabled=False` 不按模板发送，走 `build_chain` 直连（需求 5.1 语义）。

## [1.43.0] - 2026-11-16

### Added
- **路由携带模板卡配置**（数据模型）：`Route` 加 `template_card: dict|None`（`{enabled, templates}`，None=不替换）；`RouteResolver.__init__` 防御式解析（非 dict 或 templates 非非空列表 → None）。
- **`resolve` 返回 `[(Route, target)]`**：每命中路由产出全部 targets，携带路由引用（含 `template_card`），供转发链路取用；`forward_manager._resolve_targets` 同步返回 `[(Route|None, target)]`（默认组无路由 → `(None, origin)`，`handle` 用 `route.name if route else 'default'`）。保持按序命中/多命中语义不变。

## [1.42.2] - 2026-11-16

### Removed
- **D 区卡片信息区**（`cardInfo` 块 + prop + `.ci-*` 样式）：B 区 hover 浮层已展示选中卡类型/行约束/视频规则，D 区冗余块删除简化属性面板；`selInfo` 保留（B 区选中卡高亮仍用）。

### Changed
- **模板类型选择改下拉框**：3 个彩色按钮（`.type-row/.type-btn/.type-dot` 删）→ 单 `<select class="field-select">`（复用 `.field-input` 外观），占位减半，后续加类型只加一个 `<option>`；`TYPES` 保留（option 用 label），`msgType` 逻辑不变（watch 同步 + onSaveClick emit）。

## [1.42.1] - 2026-11-16

### Fixed
- **卡片宽度贴合内容**：`estN` 常数 `100→24`、系数 `14→13`（2 字→1 格、10 字→2 格），消除「内容 ~87px 卡 3X=200px」。
- **`setCardEl` 子元素实测 + 去回缩限制**：改用 `label+type` 内容自然宽（子元素，不含卡内联宽自证），去掉 `saved>=n` 回缩限制——新卡/编辑/重载都贴合内容（1 格下限保持）。

### Notes
- 内容自然宽为准（`label.offsetWidth+type.offsetWidth`），`estN` 仅作添加估宽/碰撞占位（调小后贴合）；推挤经 `recalcWidth→delta→行内链式` 正常（收缩左移回收已有）。

## [1.42.0] - 2026-11-16

### Added
- **编辑后宽度自动重测**（`recalcWidth`）：`confirmEdit` 改 label 后 `nextTick` 重测卡内容自然宽（label+type+gap+padding+左边条，DOM 实测），长改长/短改短都生效（去掉旧 `saved>=n` 回缩限制）。
- **行内推挤**：宽度变化 Δ 时同行（同 y）右侧卡链式右移（伸长）/左移回收（收缩），保持间距、画布紧凑；推挤只改 x（不触发行约束/垂直碰撞，安全）。
- **伸长超边界阻止**：推挤后最右 `x+width > BOARD_W` 则宽度回退原值 + `flashFail` 提示（画布失败卡震动）。

### Changed
- **初始宽度微调**：`estN` 常数 `150→100`（常显徽标已去，余量下调；实际宽度以 DOM 内容实测为主，floor 仅兜底）。

## [1.41.0] - 2026-11-16

### Changed
- **画布卡片移除常显行约束徽标**（同行/独排/≤5）：卡片只留 label+type，画布更简洁。
- **hover 详情浮层**：指针放卡片弹出详情（类型名/行约束可同行·可自排·每行≤N/本行占用 count/N/视频规则「视频只能在首/末行」，中间行红色警示），Teleport 到 body + fixed 视口定位（不受画布 transform/overflow 裁剪），卡上方弹出、边缘防溢出、延迟关闭防闪烁。
- **D 区「卡片信息」区**：点击画布卡选中（accent 描边高亮）→ D 区顶部同步同一行约束区（选中即看，不依赖 hover）；取消选中则隐藏。

### Removed
- 画布卡片常显 `.card-tags`（同行/自排/≤5 徽标）及样式——信息移入 hover 浮层 + D 区双通道。

## [1.40.0] - 2026-11-16

### Added
- **C 区「占位符」分类**（积木库）：7 张卡 label/url 预填转发 token（来源平台 `{source}`、对方昵称 `{peer_name}`、消息时间 `{time}`、卡片标题 `{title}`、卡片描述 `{desc}`、视频链接 `{link}`/`{link}`、封面图 `{image_url}`），转发时 `_render_text` 用真实上下文替换，恢复「转发的视频标题」等动态字段的可发现性。
- **占位符卡 token 可发现性**：占位符卡显示人类可读名 + token 徽标（类型徽标位）；点击添加后 label/url 预填 token，可直接保存。

### Fixed
- **占位符 url 透传链路**：C 区 `emit('add')` 带 url → `CardsTestTab.addBlock` → B 区 `addBlock` → `pushCard` extra（link/image_url 卡 url 预填，非占位符卡不带 url 字段）。

### Notes
- 预览诚实化：`fillPlaceholders` ctx 无值保留 `{token}` 原样（预览显示 token 字面量，转发才替换真实值，与主线「预览≠转发」一致）。

## [1.39.2] - 2026-11-16

### Fixed
- **前端透传后端 detail（核心）**：`persist` 返回 `{ok, detail}`（`templates/set` 失败时透传 `res.detail`），`saveTemplate`/`deleteTemplate` 显示具体原因（如「模板「空白模板 1」视频块只能在第一位或最后一位」），不再泛化「保存失败，请重试」。`createTemplate`/`onCardsChange` 保持静默容错（本地已生效，自动保存不打扰）。
- **B 区视频中间行提前提示**：`videoRowViolation`——拖放视频卡（kind video/video_url）落中间行时 flashFail 震动提示 + 回退原位（保存前即阻止），配合后端 `templates_set` 视频规则双保险。

## [1.39.1] - 2026-11-16

### Fixed
- **测试页 B/C 区样式主题化**：主体硬编码十六进制替换为 AstrBot 主题变量——`.card`/`.card-menu`/`.block` 背景 `#fff`→`var(--card)`；`.ruler-*` 背景 `#eef2f7`/`#dde4ee`→`var(--bg)`；行号/菜单 hover 背景→`var(--bg)`；行号边框 6 处 `#cbd5e1`→`var(--border)`；行号/`.ct.off` 文字 `#64748b`→`var(--muted)`。语义辨识色保留（分类左边框 `.t-image #a78bfa`/`.t-button #f59e0b`/`.t-divider #94a3b8`、`.ct.on` 绿、fail-badge/删除按钮红）。主题切换（浅/深）B 区卡片+行号列、C 区积木卡跟随主线变量。后续测试页样式一律 `var(--card/--bg/--border/--muted/--accent/--text)`，不硬编码 hex。

## [1.39.0] - 2026-11-16

### Changed
- **移除主线「卡片」入口，统一测试页为「卡片」**：`Sidebar.vue` 删 `cards` 菜单项、`cards_test` 改名「卡片」；`App.vue` 删 `CardsTab` import + `v-else-if`（`cards_test` 直接接续）；`store.js` 删 `cards` 条目、`cards_test` 标题「卡片 / 几何装配模板（A/B/C/D 四区）」。`CardsTab.vue` 不再被引用（死代码文件保留，build 不再打包，产物体积 438→317 kB）。
- **清理旧主线 data 块模板**：`_purge_legacy_templates`（`templates_get` 调用，幂等）只留扁平模板（blocks 全扁平卡或空），移除含主线 `data` 块模板（会在测试页 A 区错乱显示且转发走 data 渲染）；save_config + `_persist_templates_checked` 落盘兜底。转发全走扁平卡渲染。

## [1.38.0] - 2026-11-16

### Added
- **测试页聊天气泡预览**：`renderSingleBlock` 加扁平分支（`renderFlatSingle`，与后端 `_render_flat_block` 逐 kind 对齐）；`mdToHtml` 加 `[[video:…]]`→video-chip、`[[button:label|url]]`→btn 链接块；`CardsTestTab` `onPreview` 真实渲染 + 预览弹层（头像「群」+名称「接收群」+气泡 `renderPreview`，模拟上下文，空数组「暂无积木」）。测试页「预览」→ 聊天气泡实时渲染，与转发同源；主线预览行为不变（renderBlocks 主线分支未动）。

## [1.37.0] - 2026-11-16

### Added
- **前端持久化完整性（TestRegionB）**：`dupCard` 携带 `url/value`（复制自定义地址/间距卡不丢内容）；`pushCard` 支持附加字段；宽度落块——`syncWidths()` 任一变更（pushCard/拖放落位/confirmEdit/setKind/delCard）前把当前格宽写回卡 `width_cells` 随 `change` 持久化；`syncCards` 加载回填 `width_cells`（清残留 + 回填）、`setCardEl` 持久化宽度优先（DOM 测量不超则保持，超出才更新），改宽后刷新保持原宽。`width_cells` 仅前端字段（后端 `validate_block`/渲染不读，无副作用）。

## [1.36.6] - 2026-11-16

### Fixed
- **_media_chain_from_blocks 扁平感知 + 行序**：媒体链重写——扁平卡 url 取块自身（`video_url`/`image_url`/`gif` 优先块内 `url`，`video`/`image` 转发类回退 `ctx.video_url`/`ctx.image_url`），按 `(y,x)` 行序（复用 `_sort_flat_blocks`）；主线 data 块 url 取 ctx 占位符（原契约）；非 image/video 块跳过。修复 `msg_type:'media'` 测试页模板：自定义地址错取、视频变图片、顺序非行序。
- **for_media 模板选择无需改动**（原任务六目标取消）：测试页模板 `for_media:false` + 内嵌 `[[video:url]]` 已在 markdown 路径拆分，`_template(for_media)` 选择工作正常。

## [1.36.5] - 2026-11-16

### Added
- **按钮每行 ≤5 后端兜底**：`templates_set` 校验扁平卡同行按钮（按 `y` 分组，>5 拒「按钮每行最多 5 个」），与前端 `rowViolation`（`CARD_META` button `maxSameTypePerRow:5`）双保险，防外部导入/手改 config 突破 QQ 官方上限；主线按钮同行由前端 layout 分组，不重复校验。
- **宽度持久化结论**：无需后端改动——宽度 `cellN` 由 DOM 测量派生（TestRegionB），`pushCard` 不写入保存块、导出时才算 `width_cells`；后端渲染不消费宽度（Markdown 消息无格宽概念，任务四已按 `(y,x)` 行序）。手动加宽卡刷新后保持原宽属前端改动（`pushCard` 写 `width_cells`、`syncCards` 读回 `cellN`），与后端无关。

## [1.36.4] - 2026-11-16

### Fixed
- **渲染按行序 + 按钮按行分组（扁平卡）**：`render_blocks` 入口先 `_sort_flat_blocks`（扁平卡按 `(y,x)` 行序稳定重排，主线 data 块数组序不变），忠实还原视觉顺序；`_video_first` 按行序首块判视频链前后（扁平卡 `kind in (video,video_url)`，主线 `blocks[0].type=='video'`）；`_button_ys` 扁平卡按钮 y 直接取自块自身（同 y 同行合并 ActionRow，与任务 3 校验对齐）、主线从 layout 取不变；`_media_chain_from_blocks` 套排序保持媒体链行序一致。

## [1.36.3] - 2026-11-16

### Fixed
- **视频规则覆盖扁平卡**：`templates_set` 视频约束改由 `_is_video_block`（主线 `type=='video'`；扁平卡 `kind in (video, video_url)`）识别，扁平模板同样受「≤1 个、首位/末位」约束（`_chains_from_markdown` 只拆一个 `[[video:url]]`，2 个会漏字面量、中间位重排内容）。首位/末位按 `_block_order_key` 判定：扁平卡按行序 `(y,x)`（与测试页视觉顺序一致），主线 data 积木按数组序（行为不变）。

## [1.36.2] - 2026-11-16

### Fixed
- **_render_blocks 渲染测试页扁平卡**：`_render_blocks` 循环顶部识别扁平卡（`data is None and kind is not None`，与 `validate_block` 一致，主线 data 积木不误伤）委托 `_render_flat_block`——text/desc 出 label、title 出 `# label`（markdown）、image/image_url 出 `![alt](url)`（转发图 `{image_url}`、alt 缺省 title/图片）、video/video_url 出 `[[video:...]]`、gif 出 `![alt](url)`、button/link 出 `[[button:label|url]]`（url 空回退 `{link}`）、divider 出 `***`、gap 输出空。plain（非 markdown）只出 label/文案无语法残留。`render`/发布/`_header`/`_body` 共用一改全通。

## [1.36.1] - 2026-11-16

### Fixed
- **validate_block 接受测试页扁平卡**：加 `FLAT_KIND_INFO` kind 白名单（text/title/desc/image/image_url/video/video_url/gif/button/link/divider/gap，含 type 粗分类 + 必填字段）+ `_validate_flat_block`；`validate_block` 扁平判定用 `data is None and kind is not None`（主线 data 积木不误伤）。测试页模板可存进后端，主线 `data` 结构积木路径原样保留。`templates/set` 对含扁平卡模板返回 `ok:True`。

## [1.36.0] - 2026-11-16

### Added
- **卡片测试页几何装配（A/B/C/D 四区）**：合并自独立网页（8090）提供的 9 源文件——新增 `cards/test/TestPanel.vue`（区域外壳）/`TestRegionA.vue`（模板列表）/`TestRegionB.vue`（核心网格画布：缩放、单元格吸附、物理碰撞、行约束、右键菜单、边缘滚动、按住导出）/`TestRegionC.vue`（积木库）/`TestRegionD.vue`（属性面板）；`CardsTestTab.vue` 空白占位重写为完整父层（CSS Grid 四区定位 A 左全高 / B 中上 / D 右上 / C 下排横跨 + 共享状态 templates/selectedId/addRequest/exportSignal/formError + templates/get/set 持久化 + 导出 JSON）；`store.js` 描述行改「几何装配测试页（A/B/C/D 四区）」。Sidebar/App.vue 接入点此前 1.35.0 已就绪（zip 版本与主线一致）。

## [1.35.1] - 2026-11-16

### Added
- **卡片测试页组件目录文档**：`web/public/cards-test-components.html`（自包含、无 UI 框架依赖，纯说明文档）——主线入口（Sidebar/App.vue/store.js）、组件清单（TestPanel/TestRegionA-D/CardsTestTab 各路径 + 用途 + Props/Emits）、CSS Grid 四区组装 + 完整数据流、关键实现要点（kind 细类型/行约束/边缘滚动/右键菜单/按住导出）。vite 构建复制到产物，可通过 `/cards-test-components.html` 访问/下载。

## [1.35.0] - 2026-11-16

### Added
- **卡片测试页（空白占位）**：新建 `CardsTestTab.vue` 空白页，App.vue 挂 `cards_test` 标签 + `Sidebar.vue`「卡片测试」菜单项 + `store.js` 条目（`卡片测试 / 卡片测试页（空白占位）`），与正式卡片页独立，供后续开发。

## [1.34.0] - 2026-11-16

### Added
- **积木画布 msg_type 渲染模式**：template 加 `msg_type`（`markdown`=强制 msg_type:2 / `media`=强制 msg_type:7 富媒体 / `auto`=自动判定，默认 auto）；block 加静态派生 `msg_type`（markdown 组：text/heading/link/divider/button/source/peer_name/time/title/desc；media 组：image/video/media/image_url/video_url），类型决定渲染模式不可用户改。`can_insert(canvas, block)`：auto 放行全部，否则需同模式（markdown 画布拦 media 块——图集 `[alt]` 链接根因；media 画布拦 markdown 块——markdown 被 pop 纯文本/按钮被丢）。
- **编辑器**：中栏画布属性面板加 msg_type 下拉；积木库每块加渲染模式徽标（M=markdown / M7=media）；点击插入 `can_insert` 拦截 + 提示；切换画布 msg_type 后已有不兼容块黄框高亮（不自动删）。
- **运行时**：`build_chain` 按 `tpl.msg_type` 分派——markdown → 现有 msg_type:2 路径（覆盖全局 markdown 开关）；media → `_media_chain_from_blocks` 全 Image/Video 组件链；auto → 现有自动判定。`templates_set` 校验 `msg_type` 合法并透传。
- **决策**：media 画布不放行 text 块（严格，画布用途清晰；text 配图用 auto）；块 msg_type 静态派生（用户覆盖会运行时矛盾）。

## [1.33.8] - 2026-11-16

### Fixed
- **qq_official 无按钮图片不显示**：`_markdown_chain_only` 无按钮分支删掉图片转 `Image` 组件逻辑，整段 `content` 作 markdown 文本（`![..](..)` 保持 markdown，`msg_type:2` 渲染成图）；有按钮分支本就保留 markdown 内嵌，全链统一 markdown 无 `Image` 组件。docstring 同步。

## [1.33.7] - 2026-11-16

### Fixed
- **图集图片积木空 alt 不显示**：`_enrich_video` 算完 `desc` 后回写 `card`（`desc` 总有值；无 `content_title`/`title` 时回写 `card["title"] = desc`），使 `_context.title/desc` 与图片积木 `{title}` alt 非空（如 `![清库存。#森森露露卡](封面)`），QQ 渲染成图；视频卡已有 `content_title` 不覆盖，`{title}` 保持原视频标题。

## [1.33.6] - 2026-11-16

### Changed
- **移除测试卡片页，离线兜底迁入 CardsTab**：`CardsTestTab` 是 `CardsTab` 的逐行副本（唯一差异离线兜底），生产页已完整（三栏画布 + layout 全链路）。`CardsTab` catch 改离线兜底（`resetBlocks([createBlock('text', {text:'{desc}'})])`，无后端也能展示画布，行为不丢）；删 `App.vue` `CardsTestTab` import + `v-else-if`、`Sidebar.vue` `cards_test` 菜单项、`store.js` `cards_test` 条目、`CardsTestTab.vue` 文件（测试页仅被这 4 处 + 文件本身引用）。产物体积再降（410 kB）。

## [1.33.5] - 2026-11-16

### Fixed
- **视频积木删不掉**：`CardAssemblyCanvas` 视频横幅（`videoCount > 0`）加删除按钮——`removeVideo()` 找到视频积木 `emit('remove', v)`，父已接 `@remove="onRemoveBlock"` → `removeBlock(block.id)`（清 blocks + layout 条目）。横幅改 flex 两端对齐（span 文字 + ✕ 按钮），复用 `act danger` 样式。修复前视频积木不进画布、横幅无删除入口，无法删除。

## [1.33.4] - 2026-11-16

### Fixed
- **图集图片提取恒空**：`video.py:186` 把 `_im.get("url_list")`（list）传给 `_first_url`，而 `_first_url` 只认 dict（内部 `obj.get("url_list")`）→ 恒 `""`，导致 `_enrich_video` 不往 `msg.media_urls` 加图集图（`_context.image_url` 空 → **图集图片消失**）。改 `_first_url(_im)`（`_im` 是带 `url_list` 的图集图片 dict）；同一行覆盖 `detail.images` 与 `image_post_info.images` 两条来源，一处修复双收。封面 `video.cover` 提取正常（传 dict）不受影响。

## [1.33.3] - 2026-11-16

### Fixed
- **`_context` 对齐 `_classify` 取数（title/link 空）**：`_context`（message_builder.py）原只读 `itemId`/`item_id` 和 `title`/`desc`，与 `_classify`（converter.py 取数权威）不一致——图集 id 在 `card["share_item_id"]` 未读（图集 link 空）、标题未读 `content_title`（视频/图集标题常空）。补 `item_id` 读 `share_item_id`（优先级 itemId > item_id > share_item_id）、`title` 读 `content_title`（content_title > title > desc），`link` 引用 item_id 即生效；`desc`/`_jump_url` 优先逻辑不动。

## [1.33.2] - 2026-11-16

### Fixed
- **预览/画布/导出不再显示模拟占位符值**：`fillPlaceholders`（renderBlocks.js）原兜底 `|| '示例标题'` 等把缺值占位符替换成 mock 值，导致左栏 `PhonePreview`、画布薄壳组件（TextBlock/ImageBlock）、导出 JSON 的 `rendered_markdown` 三处同时失真（画布上文本块显示「示例标题」）。改为 ctx 无该键时**原样保留 `{token}`**（`v !== undefined` 才替换，空串为真实值保留空串），三处一次诚实化。后端 `/render` 端点为孤儿（已注册、前端零调用），不动。

## [1.33.1] - 2026-11-16

### Fixed
- **按钮双份显示**：`_markdown_chain_only` 的 `ActionRow.fallback_text` 原用 `[label](url)` markdown 语法，支持 ActionRow 的平台在渲染按钮时把它当 markdown 一起发出 → QQ 每钮出现「一行 markdown 链接 + 一行按钮」。改为裸 URL 纯文本 `{label}: {url}`（支持按钮的平台不再渲染成第二个可点链接；不支持的平台仍走 `Plain(f"[{label}]({url})")` 分支，可点链接不受影响）。

## [1.33.0] - 2026-11-16

### Changed
- **生产「卡片」页照搬二维装配画布**：`CardsTab.vue` 逻辑整体替换为测试页验证过的版本——`useBlocks`（blocks/layout/videoCount/applyChange/addBlock/removeBlock/duplicateBlock/resetBlocks）+ `CardAssemblyCanvas` 取代 `MessageComposer` 线性列表；草稿/模板双路回填带 layout、草稿自动保存（`watch(blocks,deep)` 防抖）发 `{blocks, layout}`、保存为模板带 layout、导出模板下载。生产页**无离线容错 catch**（异常即 `status: error`），`cards_test` 测试标签保留并存对比（验收后再下线）。`MessageComposer`/`vue-draggable-plus` 不再被引用（产物体积下降）。

## [1.32.0] - 2026-11-16

### Added
- **非按钮积木强制整行（w:2）**（消除「画布所见 ≠ QQ 所见」）：图片/文本/分割线/占位符恒 w:2 不可缩（QQ 全宽垂直堆叠，画布预览恒一致）；唯一可 w:1 的是 **button**（映射 ActionRow 可同行）。前端：`CardAssemblyCanvas` childrenSnapshot 按类型加 `minW:1/maxW:2`（按钮）或 `minW:2/maxW:2 + noResize`（非按钮）；`useBlocks.applyChange` 非按钮防御回弹恒 w:2、`resetBlocks` 回填归一化（旧草稿 w:1 非按钮残留清掉 → 重分配整行，`allocateLayout` 接受局部 ln 感知已分配项）。后端：`validate_layout(layout, blocks)` 类型感知（非按钮 `w==2`、按钮 `w∈{1,2}`），`draft_set`/`templates_set` 调用处传 blocks；残留 id 按非按钮 w==2 宽容。

## [1.31.0] - 2026-11-16

### Added
- **按钮同行分组（layout y 贯穿渲染链）**：画布两钮并排（各 w:1 同 y）在 QQ 渲染成一行多钮。`build_chain(..., layout=None)` 加 layout 参数（None 回退模板内嵌 `layout`）；用户模板分支 `_button_ys` 提取按钮积木保序 y（layout 缺项/老模板 → None 单钮独立）；`_chains_from_markdown(content, video_first, btn_ys)` 贯穿；`_markdown_chain_only(content, btn_ys)` 用 `_button_groups` 按 y 分组**连续**同 y 按钮 → 单 ActionRow 多按钮（`dyf:open:{j}` 保索引、fallback_text 空格连接），不同 y / 非连续 / y None → 每钮独立（现状）。`render_blocks`/文本渲染不动。

## [1.30.0] - 2026-11-16

### Added
- **草稿/导出带 layout + 画布硬限制**（闭环后端校验）：`loadInitial` 草稿分支回填 `d.layout`（draft_layout 独立键，`undefined` 走 `allocateAllLayout` 容错）；`saveDraft` payload 加 `layout`（写 draft_layout）；`exportTemplate` 下载 JSON 加 `layout`（深拷贝剥离 Proxy）；`CardAssemblyCanvas` options 加 `minW:1/maxW:2/minH:1/maxH:1`（与后端 `validate_layout` 对齐，用户拉不出 w>2/h>1 非法尺寸）。

## [1.29.0] - 2026-11-16

### Added
- **模板携带画布布局（前后端）**：`templates_set` 每项可选接收 `layout`（`None` 不存/不覆盖，老模板/外部导入兼容；非 `None` 时 `validate_layout` 校验，非法 `ok:False`），合法内嵌进模板对象 `{id,name,blocks,layout,for_media}`（模板是数组、layout 必须跟随模板项，非 draft 独立键）；`templates_get` 随对象带出。前端 `saveAsTemplate` payload 带 `layout`（深拷贝剥离 Proxy）；`useBlocks.resetBlocks` 支持可选 `layoutOpt` 回填优先（保留 canvasBlocks 内 id 坐标、残留/非法 id 走 `allocateLayout` 宽容），`loadInitial` 模板分支传 `first.layout` 回填。视频积木在模板仍无 layout 条目（不进画布）。

## [1.28.0] - 2026-11-16

### Added
- **后端持久化画布布局**：`draft_set` 可选接收 `layout`（`{id:{x,y,w,h}}`）——`layout is not None` 时 `validate_layout` 校验（非法返回 `ok:False`），合法写 `config["draft_layout"]`（独立键，与 `draft` 同块 `update` + 一次 `save_config`）；`layout is None` 不覆盖（兼容前端旧版只发 `{blocks}`）。`draft_get` 回传 `layout`（坏 JSON 容错回 `{}`）。`config["draft"]` 保持裸数组串零迁移，`model.py` 不动。`validate_layout` 约定：x/y 非负整数、w 限 1 或 2、h 恒 1、不校验 id 归属（前端回填时 filter）。

## [1.27.0] - 2026-11-16

### Added
- **占位符积木进画布**：`src/components/blocks/PlaceholderBlock.vue`（新，占位符薄壳：token chip + 类型名，编辑态显示 `{title}`，转发由后端 `_context` 替换真实值）；`blocks/index.js` `componentMap` 注册 7 个占位符类型（source/peer_name/time/title/desc/link/image_url，复用 PlaceholderBlock），`CANVAS_TYPES` 自动扩到 11 → `useBlocks.canvasBlocks` 纳入、`allocateLayout` 分配。`CardAssemblyCanvas` `selectableMap` 从 `componentMap` 派生（删除 4 个硬编码导入，后续新增类型自动纳入画布）。占位符可二维排版/选中/停用/复制/删除，无唯一性限制（仅 video 有「最多 1 个」）；`renderBlocks`/`PhonePreview`/生产 CardsTab 零改动（default 分支已渲染占位符 token）。

## [1.26.0] - 2026-11-16

### Added
- **卡片测试页导出模板**：中栏「导出模板」按钮，下载当前积木序列为完整测试文件 JSON（`{type, version, name, exported_at, blocks, markdown, rendered_markdown}`）——blocks 为当前模板（深拷贝剥离响应式 Proxy），`rendered_markdown` 为占位符填充（fillPlaceholders 模拟值）后的渲染 Markdown，可直接存档/导入前后端共用语料做回归。

## [1.25.0] - 2026-11-16

### Added
- **卡片装配画布（gridstack 二维排版）**：测试页（CardsTestTab）中栏线性拖拽列表 → 二维排版画布（`CardAssemblyCanvas`，gridstack 官方 v14 `GridStack`）。新增 `src/composables/useBlocks.js`（blocks/layout/canvasBlocks/videoCount/applyChange/addBlock/removeBlock/duplicateBlock/fixVideoPosition/resetBlocks；`allocateLayout` 逐行扫空位、`applyChange` 强制 h:1、视频不进画布无 layout 条目）。画布属性链路：`childrenSnapshot` + `idsKey` 只随增删积木变（`toRaw` 读坐标不建响应式追踪），`props.block` 原样透传响应式对象——属性面板改 `data` 实时更新画布且不重挂载、不丢焦点；layout 暂不持久化（回填 `resetBlocks` 重分配，saveDraft 只发 `{blocks}`）。薄壳组件保持纯内容层（画布 wrapper 负责点击选中 + 停用/复制/删除）。`renderPreview`/`PhonePreview`/生产 CardsTab 零改动。

## [1.24.0] - 2026-11-15

### Added
- **积木 Vue 组件化（组件层）**：`renderBlocks.js` switch 抽成 `renderSingleBlock`（行为零变化，原 case 原样搬入），新增 `renderBlockToHtml`（单块 → fillPlaceholders → mdToHtml）；4 个薄壳组件 `src/components/blocks/`（TextBlock/ImageBlock/DividerBlock/ButtonBlock）+ `componentMap`/`CANVAS_TYPES`。divider/button 不走 renderBlockToHtml（mdToHtml 不认 `***`/`[[button:...]]`），由 DividerBlock（`<hr>`）/ButtonBlock（`打开视频` 按钮）独立渲染。`renderPreview` 对外输出零变化。原 CardsTab 未动，正常业务运行。

## [1.23.0] - 2026-11-15

### Added
- **卡片测试页**：复制 `CardsTab.vue` → `CardsTestTab.vue`，侧栏加「卡片测试」入口（`cards_test`），独立于正式卡片页，用于测试推送卡片改造（组件共用 cards/ 组件）。

## [1.22.0] - 2026-11-15

### Added
- **图集/作品分享卡跳转按钮**：`enrich_video` 算好的跳转链接（`/note/` 图集 / `/video/` 视频）回写 `card["_jump_url"]`，`_context.link` 优先读它（补 `share_item_id` 取不到缺口）；`auto_btn_url` 条件放宽至「视频卡 或 图集分享卡（IMAGE + share_item_id/_jump_url）」，url 同源 `_context.link`。图集分享卡转发也挂「打开视频」按钮。

## [1.21.3] - 2026-11-15

### Changed
- **按钮不可配置、恒跳转视频链接**：按钮积木移除 url 自由输入（失败源：非 https/非占位符值被前后端校验拒绝 → 保存失败 → 转发走旧默认模板）。`BLOCK_TYPES.button` data 置空、`validate_block`/`validateBlock` 按钮无约束、渲染恒 `[[button:打开视频|{link}]]`（转发替换为视频链接）、PlaceholderLibrary 按钮属性区改不可配置说明。

## [1.21.2] - 2026-11-15

### Fixed
- **模板落盘静默失败**：`templates_set` 落盘依赖 `save_config()`，AstrBot `save_config` 用 revision 乐观锁——并发/子进程（`gateway_mode: subprocess` worker 写登录态）会静默跳过模板写盘（不抛异常、返回 ok:True），重启后 `config.templates` 回迁移默认。改为 save + 读回验证 + 失败原子直写（`_persist_templates_checked`，`asyncio.to_thread` 非阻塞），确保模板真正落盘。

## [1.21.1] - 2026-11-15

### Fixed
- **按钮 url 占位符被拦截**：按钮积木 url 填 `{link}`（或留空）被 `^https?://` 校验拦截，模板保存失败 → 转发走默认模板无按钮。校验改为允许空（默认 `{link}` 回退）/ 占位符（`{...}` 转发时替换）/ http(s)。`_render_blocks` button url 空 → `{link}`；`_markdown_chain_only` btn_pattern url 可空 + 空降级；前端 validateBlock/renderBlocks 同步。

## [1.21.0] - 2026-11-15

### Added
- **按钮积木（button）**：积木序列插入 → 转发时渲染 `ActionRow` 按钮（QQ keyboard，`UrlAction` 打开链接）。渲染标记 `[[button:文案|地址]]`，`_markdown_chain_only` 提取为 `ActionRow`（每个一个），`fallback_text` 降级链接文本。校验：文案 ≤10 字、URL 必须 http(s)。前端 `BLOCK_TYPES`/`renderBlocks`/`PlaceholderLibrary`（文案+链接）/`MessageComposer`（summary）加 button。
- **视频卡自动按钮**：默认模板视频卡长链接改挂按钮——正文不再追加长 URL，拆第二条 Markdown 链挂「打开视频」按钮（富媒体链会丢 keyboard，按钮独立链）。`_body` 加 `append_link` 参数。
- **图片+按钮可同模板**：有按钮时图片保留 Markdown 内嵌（`![](url)` 文本，消息保持 msg_type=2 按钮合法），无按钮时图片转 Image 组件（富媒体路径，现状不变）。

## [1.20.0] - 2026-11-15

### Changed
- **AstrBot 依赖提升**：`astrbot_version` 从 `>=4.16,<5` 提升至 `>=4.29.4,<5`——`>=4.29.4` 才提供 `Comp.ActionRow` 跨平台按钮组件，低于此版本组件不存在。README 同步。

## [1.19.2] - 2026-11-13

### Fixed
- **添加积木挤动视频积木**：`addBlock` 非视频积木按 `selectedIndex+1` 插入，若选中视频则视频被挤到中间（违反首位/末位约束，草稿不保存、预览顺序错乱）。改为避开视频：视频首位则插视频后、末位则插视频前。
- **复制视频积木**：禁止（违反"最多 1 个"约束，提示）。
- **加载旧草稿/模板**：视频积木若在中间移到末位（同添加行为）。

## [1.19.1] - 2026-11-13

### Fixed
- **积木操作按钮失效**：`useDraggable` 容器监听 mousedown，操作按钮（删除/复制/启停）的 mousedown 冒泡被 sortable 判定为拖拽起点，轻微移动吞掉 click。3 个按钮加 `@mousedown.stop`，阻止拖拽在按钮上启动。视频积木（首位/末位约束吸附）最易触发。

## [1.19.0] - 2026-11-13

### Changed
- **视频积木拆两条消息**：Markdown 消息只支持文本/图片/链接，视频须走群聊富媒体上传——有视频积木时 `build_chain` 返回 `list[MessageChain]`（视频链 + Markdown 链，顺序按积木位置：首位视频在前、末位视频在后），`forward_manager`/`retry_manager` 按顺序循环 `send`。`_chains_from_markdown` 拆出 `[[video:url]]` → `Video.fromURL` 富媒体链，Markdown 链只含文本/图片/链接（`_markdown_chain_only`）。
- **视频积木约束**：最多 1 个且必须在第一位/最后一位（前端 `validateBlocks`/拖拽吸附/添加自动放末尾 + 后端 `templates_set` 权威校验）。
- **手机预览两条气泡**：PhonePreview 有视频积木 → 视频气泡（▶ 视频）+ Markdown 气泡，顺序按积木。

## [1.18.0] - 2026-11-13

### Added
- **视频积木（video）**：积木序列插入「视频」积木 → 转发该位置发**原视频**（去水印直链 `Video.fromURL`），与图片/文本混排、位置自由。渲染标记 `[[video:{video_url}]]`，`_chain_from_markdown` 解析成 Video 节点（图片 `![alt](url)` 仍解析 Image，其余 Plain）。`_context` 加 `video_url`、`_PLACEHOLDER_TOKEN` 加 `video_url`。前端 `BLOCK_TYPES`/`renderBlocks`/`PlaceholderLibrary`（alt 属性）/`MessageComposer`（summary）加 video。视频直链为空 → 积木渲染占位文本不报错；默认模板不自动发视频（仅主动插积木）。渲染语料加 4 组 video 用例，前后端 23/23。

## [1.17.0] - 2026-11-13

### Added
- **视频直链采集（第一步）**：`InboundMessage` 加 `video_url` 字段；`_enrich_video` 存 `detail.play_url` 并日志打印（含长度）。验证视频直链拿取，为后续 `Video.fromURL` 转发做准备。

## [1.16.4] - 2026-11-13

### Changed
- **编辑器隐藏左右栏标题**：`.cards-app .col-left/.col-right .col-head` 隐藏（手机预览/积木栏标题），中栏标题与保存按钮不动。

## [1.16.3] - 2026-11-13

### Fixed
- **用户模板图片积木 QQ 空白**：用户模板分支 `return MessageChain([Plain(content)])` 发的是 `![alt](url)` 纯文本，QQ 不渲染 markdown 图。新增 `_chain_from_markdown`：用正则提取 `![alt](url)` → `Image.fromURL`（真实图片节点），其余文本保持 `Plain`——结构积木图片与默认模板一样走 `Image` 组件。非 markdown 场景维持 `Plain`。`fillPlaceholders` 的 `image_url` 默认示例封面（预览无 ctx 时 `![..]()` 不再空 URL）。

## [1.16.2] - 2026-11-13

### Added
- **图片积木（image）**：用户模板可自由定位图片位置——积木序列中插入「图片」积木，渲染为 `![alt](image_url)`（markdown），位置由积木决定，不再固定跟在文本后。alt 可留空（默认用标题）。`_template_embeds_image` 检测 image 积木（含旧 media 积木）→ markdown 场景跳过 Image 组件（图片由积木内嵌，不重复 append）。前后端同源（`BLOCK_TYPES` 加 image、`renderBlocks`/`_render_blocks` 加 image 分支、PlaceholderLibrary 加 alt 属性编辑、MessageComposer.summary 加 image）。渲染语料加 4 组 image 用例，前后端 19/19。

## [1.16.1] - 2026-11-13

### Fixed
- **空模板保存失败**：`templates_set` 拒绝空 blocks（`not blocks`），但空 blocks 合法——`_is_user_template` 对空 blocks 返回 False → 走默认模板（正文+链接+图），即「清空拼装区=用默认」。改为仅校验必须是列表，允许空。

## [1.16.0] - 2026-11-13

### Added
- **用户模板 = 整条消息**：`build_chain` 用户模板（积木 blocks 非空且非 `auto`）→ 积木渲染即发送内容，不再附加正文/媒体（占位符积木取视频卡字段 `{title}/{desc}/{link}/{image_url}`）。
- **默认模板回退**：迁移生成的默认模板（`header_template` → text 积木）标 `auto:true`——未设置用户模板时保持现有行为（`#满穗`+视频链接+封面图），不因迁移误判用户已设模板。

## [1.15.8] - 2026-11-13

### Fixed
- **群聊好友来源不匹配**：`router.matches` 群聊分支原为 `return not self.senders_include`（好友来源路由不接群聊）——群聊消息发送者是来源卡好友时也不匹配（若群聊先到则丢）。改为 `senders_include` 非空时按**发送者**（`peer_id`）匹配群聊消息；`groups_include` 优先按 `group_id`；都空匹配全部。单聊分支不变。

## [1.15.7] - 2026-11-13

### Changed
- **路由调试日志 3 处**：`config_set` 保存时打印完整路由配置（types/senders/groups/targets）；`RouteResolver.__init__` 末尾打印路由表构建（含 `all_targets`，确认 targets 空丢弃）；`forward_manager` 无匹配时打印消息（type/conv_type/group_id/peer_id）+ 全部路由详情。

## [1.15.6] - 2026-11-13

### Fixed
- **删边不触发（根因）**：`@edges-delete` 在你环境不触发 → `onEdgesDelete` 未执行 → `targets`/`senders_include` 从未清、未保存 → 连一条线 `buildEdges` 把未清掉的已保存连接全画出来。改用 `@edges-change`（监听 edges 任何增删变化，删除必然 `type:'remove'`，且被删边只剩 id）——`onEdgesChange` 按**边 id** 解析清路由（src 边 `e|src|{sid}|{ri}` 清 `senders/groups_include`，route 边 `e|route|{ri}|{k}|{ti}` 清 `targets`），删边后 `scheduleLiveSave` + `buildEdges`（此时已清，不重画残留）。

## [1.15.5] - 2026-11-13

### Changed
- **删边调试日志**：`onEdgesDelete` 首行加 `console.log('[dyf] onEdgesDelete 触发 n=… 边=[…]')`，便于排查删边解析（浏览器控制台查看）。

## [1.15.4] - 2026-11-13

### Fixed
- **删边未生效（线删了还在已保存状态）**：`onEdgesDelete` 仍用 `d.route`（边 `data` 存的 route 引用）——`loadConfig` 替换后是失效旧对象，`splice` 改不到当前 `store.routes`，`buildEdges` 重画把已保存的线画回来。改从**边 id 解析路由索引**直取当前 `store.routes`（src-route 第 4 段 / route-tgt 第 3 段，正则 `^e\|(?:src\|[^|]+\|(\d+)|route\|(\d+))`），解析失败回退 `d.route`。

## [1.15.3] - 2026-11-13

### Fixed
- **自动连线 bug（移动/改值误触发重画线）**：`TopologyFlow` 删「结构自动重建」watch（getter 含 `targetList`/`customSources` 整个数组 + `pos`，移动/改值也触发 `build`→`buildEdges` 重画线）；改各增删改操作**显式** `build()`（addSource/delSource/addTarget/delTarget/addRoute/delRoute/moveRoute）+ `updateTarget` 加 `buildEdges()`；`onDragStop` 不加 build（节点移动由 VueFlow 自身处理，边自动跟随）。保留类型/来源连接变化重画边 watch + 保存 watch + onConnect/onEdgesDelete 显式 buildEdges。

## [1.16.0] - 2026-11-13

### Added
- **连线状态日志**：`config_set` 保存 routes 时打印每条路由的 `targets`（targets 非空优先，兼容旧 `target`），便于确认连线是否落盘（`[dyf] 路由 '…' 连线状态: targets=… (N 个目标)`）。

## [1.15.2] - 2026-11-13

### Fixed
- **路由连线 targets 丢失**：`TopologyFlow.onConnect` 用 `nodes.value.find`（渲染节点快照）取 route——`loadConfig` 异步替换 `store.routes`（条数/`target` 未变）后 watch 不触发节点重建，连线把 `targets` push 进**旧对象**，保存的是新 `store.routes`（targets 空）→ 后端 `RouteResolver` 丢弃。改用**索引直取 `store.routes[+id.split('|')[1]]`**（src→route 与 route→tgt 两处）；watch getter 补 `routes.map(r=>(r.targets||[]).join(','))` 让 `targets` 变化触发节点重建。`scheduleLiveSave` 空 targets 校验未做（会误报「已连 src 未连 tgt」中间态）。

## [1.15.1] - 2026-11-13

### Fixed
- **构建产物缺失**：`views/status/assets/index-DC3D80qk.css` 清理时误删（与上轮 hash 相同被当旧文件 rm），`index.html` 引用它 404 导致 webui 无样式（背景/图标/布局全丢）；重建恢复（hash 不变）+ git 补跟踪。

## [1.15.0] - 2026-11-13

### Added
- **占位符积木库重构**：`model.py` 新增 `PLACEHOLDER_BLOCK_TYPES`（source/peer_name/time/title/desc/link/image_url），`BLOCK_TYPES` = 7 占位符 + text + divider（旧 heading/media/link/button 移除）；`message_builder._PLACEHOLDER_TOKEN` + `_render_blocks` 占位符积木输出 token（转发由 `_context` 替换真实值），旧类型分支保留容错旧模板。
- **前端占位符积木库**：`blockTypes.js` 重写（`PLACEHOLDERS`/`PLACEHOLDER_LIST`/`STRUCTURAL_TYPES`/`placeholderToken`/`isPlaceholder`）；新增 `PlaceholderLibrary.vue`（占位符 7 格 + 结构积木 + 属性编辑，主题变量）；`MessageComposer.summary`/`renderBlocks` 支持占位符积木；`CardsTab` 换用（`BlockLibrary.vue` 死代码删除）。
- **渲染语料重写**：`render_fixtures.json` v2 15 用例（占位符积木单测/组合/plain + 旧类型容错），前后端 **15/15 匹配**。
- **vite.config** 加 `allowedHosts:['.monkeycode-ai.online']`（预览用）。

### Fixed
- **link 同源**：`renderBlocks.js` 删除旧 `case 'link'`（`[text](url)`），link 积木走占位符 default（token）——与后端 `_PLACEHOLDER_TOKEN` 一致。

## [1.14.2] - 2026-11-13

### Fixed
- **卡片页深色主题**：`CardsTab`/`BlockLibrary`/`MessageComposer` 硬编码浅色改为全局主题变量（`var(--card)/var(--bg)/var(--border)/var(--text)/var(--muted)/var(--accent)/var(--bad)`）；`style.css` 新增 `--accent-soft`（`#EBF2FE`/`rgba(88,166,255,.16)`），`.vue-flow__handle` 白描边改 `var(--card)`。深色下卡片页随主题；`PhonePreview` 保留「真机」白屏模拟（刻意设计）。

## [1.14.1] - 2026-11-13

### Fixed
- **卡片页保存失败**：`CardsTab.vue` `saveDraft`/`saveAsTemplate` 把 `blocks.value`（Vue 深度响应式 Proxy）直接传桥接 SDK——`window.postMessage` 结构化克隆无法克隆 Proxy（`[object Object] could not be cloned`）。改为 `JSON.parse(JSON.stringify(...))` 剥离响应式代理（与 `actions.js:58 saveConfig`/`ConfigTab` 同一约定）。

## [1.14.0] - 2026-11-13

### Added
- **推送积木化编辑器（前端三栏）**：`web/src/components/cards/`（`blockTypes.js`/`renderBlocks.js`/`PhonePreview.vue`/`BlockLibrary.vue`/`MessageComposer.vue`）+ 重写 `CardsTab.vue`——左手机实时预览 / 中积木序列编排（`vue-draggable-plus` 拖拽、选中/启停/复制/删除）/ 右积木库 + 属性编辑；对接 `messages/draft`（加载草稿→模板→默认，自动保存防抖）、`templates/get`、`templates/set`（保存模板）。
- **前后端同源**：`renderBlocks.js` 修正 media `\n\n` 连接、加 `markdown` 参数（plain 模式）、空块跳过——与后端 `_render_blocks` 规则一致，跑 `render_fixtures.json` **17/17 匹配**。
- **依赖**：`vue-draggable-plus@^0.6.1`。

## [1.13.1] - 2026-11-13

### Added
- **渲染测试语料**：`dyf_core/render_fixtures.json`——17 组积木用例（单积木 6 类 / 多积木组合 / 占位符 / 图片链接 / 媒体链降级 plain / 空 blocks）+ 标准模拟 ctx + 期望输出（后端 `render_blocks` 权威实现）；前端 `renderBlocks.js` 跑同一套语料对比，保证预览与转发一致。

## [1.13.0] - 2026-11-13

### Added
- **积木数据模型（B1）**：6 类积木 `text/heading/media/link/button/divider`；`block={type,data}`；模板预设 `{id,name,blocks,for_media}`；`model.validate_block`（type 白名单 + 按类型必填校验）。
- **积木渲染（B2）**：`MessageBuilder._render_blocks` 积木序列→文本（heading `# title`、media `![title](img)`、link/button `[text](url)`、divider `***`，plain 模式去 Markdown）；公开 `render_blocks`（占位符统一替换）——预览（模拟 ctx）与转发（真实 ctx）共用同源；`_header` 改用积木渲染，content 字符串路径保留兼容。
- **存储 v2（B3）**：`templates` 元素改 `{id,name,blocks,for_media}`；新增 `draft`（blocks JSON 字符串）；`_migrate_templates` v1 content→text 积木、幂等 v2。
- **API（B4）**：`render`（积木渲染预览同源）、`messages/draft` GET/POST（草稿暂存）、`messages/publish`（积木渲染→send_raw_text 到目标）；`templates/set` 改积木类型+block 结构校验。

## [1.12.1] - 2026-11-13

### Fixed
- **模板保存后不生效**：`MessageBuilder` 改为动态读 config 引用（`config` 参数，`_template_content` 渲染时 `self.config.get("templates")` 读）——`templates_set` 更新 `fm.config["templates"]` 后**即时生效**，无需手动重载插件；`ForwardManager` 构造传 `config=config` 引用。

## [1.12.0] - 2026-11-13

### Added
- **推送卡片编辑器**（任务 7）：`CardsTab.vue` 模板列表编辑（名称/内容/卡片类型/Markdown/媒体链开关）+ 保存（`templates/set`，校验错误前端展示）。
- **卡片类型骨架**：纯文本/标题+正文/图文/链接/按钮 五类，切换用对应骨架填充 content（`{image_url}` 运行时用转发原图填充）。
- **占位符快捷插入**：白名单 7 个占位符点击插入；`{{`/`}}` 转义说明。
- **图片预览**：本地图 FileReader dataURL 仅预览（运行时用 `{image_url}` 原图），标注「实际图片以转发消息原图为准」。
- **手机预览**：最小 Markdown 渲染 + 标注「以实际收到为准」（Web CSS 与 QQ 实际渲染有差异）。

## [1.11.0] - 2026-11-13

### Added
- **媒体链降级**（任务 6）：`build_chain` 检测媒体链（视频/语音/文件，非图片卡）→ `for_media` 模板 + 强制纯文本（`markdown_enabled` 仍开也不发 Markdown，避免语法原样暴露）；媒体组件照发 `[附件]`。
- **adapter 降级**：markdown 发送失败由 adapter 自带 `_send_with_markdown_fallback` 自动降纯文本（免费获得）；图片渲染失败先做「仅文本降级」（文本保留，图片丢失），图片回退留后续增强。

## [1.10.0] - 2026-11-13

### Added
- **模板核心渲染**（任务 3）：`MessageBuilder` 新增 `templates/markdown_enabled/sanitize_body` 参数；`_context` 提供 `{source}/{peer_name}/{time}/{title}/{desc}/{link}/{image_url}` 占位符上下文；`_render_text` 用 `.format()` 容错（`{{`/`}}` 转义生效，未知键回退逐键替换）。
- **Markdown 感知渲染**：`markdown_enabled` 开 → 模板渲染保留 Markdown 字符（`**`/`` ` `` 等）；关 → `_sanitize` 净化。正文净化独立由 `sanitize_body` 控制（默认 true）。
- **图片内嵌**：markdown + 模板含 `{image_url}` → 跳过 Image 组件与卡片图（模板已内嵌 `![..](url)`），避免重复图片。
- **ForwardManager**：`MessageBuilder` 构造传入 `templates/markdown_enabled/sanitize_body`（config 透传）。

## [1.9.0] - 2026-11-13

### Added
- **模板 API + 保存校验**（任务 5）：新增 `douyin_dm_mover/templates/get`（返回模板列表 + markdown_enabled/sanitize_body/max_message_length）与 `templates/set`（保存模板并落盘，不触发插件重载）。
- **占位符白名单校验**：`_bad_placeholders` 正则扫描 `{xxx}`（跳过 `{{`/`}}` 转义），仅允许 `source/peer_name/time/title/desc/link/image_url`；非法占位符或内容超 `max_message_length` → 明确错误信息拒绝保存（替代静默回退）。
- **模板规范**：保存时归一化 `{id,name,content,markdown,for_media}`，id 唯一校验。

## [1.8.0] - 2026-11-13

### Added
- **模板存储 schema + 迁移**（任务 4，存储结构先行）：`_conf_schema.json` 新增 `sanitize_body`（默认 true）、`templates`（list，元素 `{id,name,content,markdown,for_media}`）、`template_version`（int，默认 0）；`markdown_enabled` 默认改 true；`header_template` 标记 legacy（保留读取兼容勿删）。
- **配置迁移**：`ForwardManager.__init__` 加载配置时执行 `_migrate_templates`——`template_version` 缺失/0 且存在 `header_template` → 迁移为 `templates[0]`（`content=header_template`，`markdown=markdown_enabled`），置 `template_version=1`；幂等只跑一次，不写盘（重载重迁无副作用）。

## [1.7.2] - 2026-11-13

### Added
- **Markdown 发送层**（任务 2，改造地基）：`MessageSender` 加 `markdown_enabled`（config 传入），`send()` 时 qq_official + 开关开启 → `chain.use_markdown(True)`（官方已无需申请；带媒体链 adapter 自动 pop markdown 走 msg_type=7）；aiocqhttp 不生效维持纯文本；`_conf_schema.json` 加 `markdown_enabled`（默认 false）。

## [1.7.1] - 2026-11-13

### Added
- **推送卡片编辑页地基**（新 Tab「卡片」）：空白占位页，作为后续推送卡片模板/样式编辑的开发地基；导航接入（Sidebar/MobileNav/TITLES/App）。

## [1.7.0] - 2026-11-13

### Added
- **路由页目标卡加 UMO 会话下拉**：目标卡无 UMO 下拉、群列表通常不含 qq_official 群 openid UMO（官方机器人群目标只能靠 UMO 会话选）。`TargetNode` 目标类型下方加「选择已记录会话…」下拉（`store.umos`/`apiGet('umos')`），`pickUmo` 一次写回三字段（adapter/kind/value 从 `umo.split(':')`）；保留群列表 select + 手输兜底。

## [1.6.1] - 2026-11-13

### Fixed
- **umos 端点恒空**：`web_request` 是 `PluginRequestProxy`（无 `app`，`__getattr__` 转发到 `PluginRequest` 也无）→ `getattr(web_request,"app",None)` 恒 None → services None → 提前返回"无服务"；且 `list_active_umos()` 是 **async** 未 await → coroutine 遍历异常。修复：取原始 FastAPI request（`PluginRequest._request`）`.app.state.services.sessions`（与 AstrBot `get_service` 同一路径）+ `await sessions.list_active_umos()`。

## [1.6.0] - 2026-11-13

### Added
- **UMO 会话下拉改后端端点**（`/umos`，免 token/无 CORS）：原生 fetch `/api/v1/sessions/active-umos` 有认证 401/403、同源 CORS、display_name 缺失三问题；改 `dashboard.umos` 进程内调 `SessionManagementService.list_active_umos()`（免 Dashboard token），前端 `apiGet('umos')`（bridge SDK，无 CORS），display_name 缺失回退完整 umo；保留手输兜底。

## [1.5.0] - 2026-11-13

### Added
- **设置页 UMO 字段加会话下拉**（active-umos）：`ConfigField.vue` umo 字段顶部加会话下拉（原生 fetch 直调 AstrBot 全局 `/api/v1/sessions/active-umos` + Bearer token），选项 value=umo/label=display_name||umo，选中写完整 UMO；保留下方 adapter+群号手输兜底（未记录会话）；认证失败/跨域静默。

## [1.4.0] - 2026-11-13

### Added
- **群聊入站识别**（conversation_id 形态推断）：纯数字 `^\d+$` → 群聊(type=2)，`0:1:uid:secuid` → 单聊；`resolve_conv` 透传 conversation_type/group_id/sender_id；去重/限流按 `group_id or peer_id` 聚合。
- **群列表拉取**（HTTP protobuf cmd=2006）：`POST imapi3-normal.zijieapi.com/v1/conversation/list`，vendored/proto 加纯 Python 编码；实测修复 cmd=2006/string 类型/inbox_type 删除/sort_type=2（TYLOO 拉到）。
- **群来源前端可见**（frontend）：来源卡好友/群聊切换 + 群下拉；路由 `groups_include` 匹配（群聊按 group_id、好友路由不接群聊）；`Route.matches` 分流。
- **群聊页**（新 Tab）：卡片形式显示群聊，点卡片显示群成员 uid+role（群主/管理员/成员）+ 昵称/头像。
- **群成员/消息发送者昵称头像**（`im/user/info` 批量）：`fetch_user_info` 去重 ≤50/批 + 缓存；`receiver` 补 sender_sec_uid(field 14)；`fetch_groups` 合并成员昵称/头像；`_lookup_nickname(uid,sec_uid)` 好友缓存优先→sec_uid 查。
- **default_target_group/alert_target 用 UMO 选择器**（`_special:"umo"`）：配置页「选择会话」按钮存完整 UMO；`_resolve_targets` 用 `normalize_target`（兼容 UMO/纯群号/qq:group，避免双重前缀）。
- **qq_official 强制群聊**：`is_qq_official_group_target`——qq_official 非 GroupMessage 拒绝（加载剔除+发送跳过），aiocqhttp 私聊保留。

### Fixed
- **device_id hex 握手 400**：派生 sha256 hex（含 a-f）被抖音 WS 拒；改数字派生（`int(sha256,16)%10**19`）+ 配置/缓存值 isdigit() 校验 + 登录写回仅数字。
- **profile 全空**：`fetch_desktop_self_profile` a_bogus 签名端 `data.user` 为空；改 `_fingerprint`（desktopFingerprint query 无 a_bogus）→ 完整 uid/nickname/sec_uid/avatar。
- **群聊来源加载丢失 type/group_id**：`loadConfig` 只保留 id/uid/nickname/pos；改保留 type/group_id/group_name + addSource 默认类型 + SourceNode find 真实项写回。
- **qq_official 目标卡永远缺失**：platforms 端点无 metadata 丢弃；改回退实例 `config.id`（manager.load_platform 用 platform_config["id"] 作实例标识）。
- **webchat 默认隐藏**：platforms 端点按 `advanced_target_cards` 控制 webchat 显隐。
- **删除键 Backspace**：`delete-key-code` 补 `['Delete','Backspace']`。
- **群成员/最后发送者昵称实测全空**：抖音 IM proto 全链路不返回昵称；保留 uid+role（可靠）+ last_sender uid；昵称走 `im/user/info`（独立用户信息接口）。

## [1.3.1] - 2026-11-12

### Fixed
- **真实头像永远不拉取（profile 重取条件错误）**：登录成功时 `gateway.py` 设 `_profile`（登录后端风控时写空头像 dict `{uid, nickname:"", avatar:""}`）但不设 `_profile_ts`（保持 0）；`profile()` 重取条件只按"`prof` 为空"→ 空头像 dict 非空 → 跳过重拉；`time.time()-0<300` 为 False → 不走缓存 → 返回空头像。修复：`profile()` 重取条件改「头像缺失或已过期」（`not prof or not prof.get("avatar") or stale`）；`gateway.py` 登录成功补设 `_profile_ts = time.time()`。
- **头像坏 URL 反复失败（前端）**：`Sidebar.onAvatarError` 若 `e.target.src` 匹配 `store.profile.avatar` 且非 `data:`，先清空 `store.profile.avatar`（触发 computed 落到 cached/logo），避免重渲染又触发 error → 一直 logo。

## [1.3.0] - 2026-11-12

当前阶段成果收尾（登录后端改造推迟，待更合适方案）。自 1.2.64 起累计：

- **BDTicket 产票改造**（探针实测复刻）：登录前发布公钥 + 解析 `Bd-Ticket-Guard-Server-Data` 响应头产票；`bd_ticket_headers` 修 `ree-public-key`（客户端公钥）+ `web-sign-type`（pub.→hmac）两错。
- **www cookie 导入免私钥**：`bd-web-sign-page-guard` cookie 自带完整材料（ts_sign + ree_public_key + web_version + web_sign_type）直抄，无需私钥/重签。
- **域隔离**：imdesktop 与 www 两个登录系统；`friends` 分域——familiar 用 imdesktop 主登录态，following/follower 用 www 登录态（`session.save_www`/`load_www` 独立存储）；`import_login` 不覆盖主登录态。
- **一条路由卡连多个目标卡**：`Route.targets[]` + `_route_diff` 比较列表；前端 `targets[]` 贯穿 + 旧 `target` 归一化迁移。
- **登录/保存/登出/前端系列修复**：Vue Proxy structured clone、刷新二维码代次计数、登出清 `worker_config.json`、`session.save` 保留 www/sec_uid、路由卡对象引用、`Delete` 断开、familiar 软失败等。

## [1.2.73] - 2026-11-12

### Added
- **一条路由卡连多个目标卡**：`Route` 增加 `targets: list[str]`（`target` 保留兼容旧配置）；`resolve` 对每命中路由产出全部 targets（`forward_manager._resolve_targets` 已支持多对不变）；`_route_diff` 比较 `targets` 列表。前端 `r.target → r.targets[]`：`addRoute`/`onConnect`(push)/`onEdgesDelete`(splice)/`buildEdges`(遍历 + 边 id 含目标下标)/`delTarget`/`updateTarget` 全改；`loadConfig` 归一化旧 `target` → `targets: [target]`（兼容既有配置）。

## [1.2.72] - 2026-11-12

### Fixed
- **路由卡删错卡（位置索引失效）**：`RouteNode` 用节点构建时的 `store.routes` 位置索引（`data.index` 快照）做删/移/边/连接；`moveRoute` 原地交换后 watcher（只在 `routes.length`/`targets` 拼接串等变化时 `build()`）不触发——长度不变、target 相同时 join 不变 → 节点 `data.index` 依旧 → 交换后点 A 卡 `×` 删 `routes[0]`（实为 B）。修复：路由卡删/移/边删除/连接/拖拽全改用**路由对象引用**（`indexOf(route)`/`data.route`），不再用位置索引。

## [1.2.71] - 2026-11-12

### Fixed
- **连线断不开（删除键不匹配）**：`TopologyFlow.vue` 提示「选中连线按 `Delete` 断开」但 `<VueFlow>` 未配 `delete-key-code`，`@vue-flow/core` 默认删除键是 `Backspace`——按 `Delete` 不被识别，`edges-delete`/`onEdgesDelete` 不触发（删除链路本身通，卡在按键一环）。修复：补 `:delete-key-code="'Delete'"` + `delete-key-code-prevent-default`（与提示一致）。

## [1.2.70] - 2026-11-12

### Fixed
- **`session.save` 覆盖丢失 www 登录态 + sec_uid 空**：每次登录重建整个 data dict 覆盖 session.json——`www` 键丢失 → `load_www()` 返回 `{}` → `dashboard.friends` 的 `www_http=None` → `fetch_contact_lists` `with_www=False` → following/follower 整段跳过（静默）；www 登录（`alemonjs_www`）不带 sec_uid → save 落空 → `if with_www and uid and sec_uid` 不满足 → 跳过。修复：`save` 保留旧值兜底（uid/sec_uid 空时保留旧值）+ 保留 `www` 键（域隔离独立存储）。

## [1.2.69] - 2026-11-12

### Fixed
- **following/follower 不显示（sec_uid 未持久化）**：`dashboard.friends` 的 uid/sec_uid 靠 profile 实时拿；familiar 8（风控）时 profile 也失败 → `sec_uid=""` → `fetch_contact_lists` 的 `if with_www and uid and sec_uid` 不满足 → following/follower 整段跳过（不是失败，是没执行）。修复：`session.save`/`build_auth` 持久化 `sec_uid`；`AlemonjsResult` 加 `sec_uid`（profile 提取）+ `gateway`/`subprocess_gateway` alemonjs 分支 `auth.sec_uid = result.sec_uid`；`dashboard.friends` profile 失败时 fallback session 的 uid/sec_uid（不只 uid）。

## [1.2.68] - 2026-11-12

### Changed
- **去重 + 精简（低风险）**：`fetch_friend_list` 内联构造用户项改用 `_user_entry`（去 ~25 行重复）；删 REL 调试 `logger.info`（每好友一行，三态已定生产噪音）；`CERT_HEADERS`/`COOKIE_KEYS` 诊断日志降 `debug`（探针残留）。
- **删 bd_ticket.py 死代码**：`_pem_body`/`_server_pub_point`/`_hkdf_sha256`/`derive_ecdh_key`/`get_req_sign`/`get_req_sign_hmac`（约 60 行 ECDH/HMAC 签名残留——只读 4 头不签名，回关 follow 走 imdesktop 也不用）+ 连带 `_P256_SPKI_PREFIX`/`hashlib`/`hmac`/`VerifyingKey`/`sigencode_der` import。

## [1.2.67] - 2026-11-12

### Fixed
- **familiar 失败阻断整个 friends**：`fetch_contact_lists` 的 `fetch_friend_list(http)` 无 try 包裹——familiar 失败（如 status_code=8）抛异常阻断整个 friends，following/follower 也不执行。修复：familiar 软失败（记 `http.familiar_error`），与 following/follower 的 `www_errors` 对称；`dashboard.friends` detail 透出 `familiar_error`/`www_errors`（两者都失败时合并提示）。

## [1.2.66] - 2026-11-12

### Changed
- **域隔离改造（探针决定性验证复刻）**：imdesktop 与 www 是两个登录系统，alemonjs（imdesktop）sessionid 不能被 www 接口识别。`friends` 按 cookie 来源分域：familiar 用 imdesktop 主登录态（现状），following/follower 用 www 登录态（`session.load_www`，导入的 www cookie + `bd-web-sign-page-guard` 免私钥 4 头），合并返回；无 www cookie 时 following/follower 提示「需导入 www cookie」。`import_login`（worker + SubprocessGateway）改存 www 独立（`session.save_www`），不覆盖主登录态、不重启 worker（WS/familiar 保持 imdesktop）；`fetch_contact_lists` 加 `www_http` 参数（分域）。

## [1.2.65] - 2026-11-12

### Changed
- **www cookie 导入免私钥（探针决定性验证复刻）**：只读接口（following/follower）4 头无需私钥、无需 HMAC——`bd-web-sign-page-guard` cookie 自带完整材料（ts_sign + ree_public_key 客户端公钥 + web_version + web_sign_type），直接抄字段即可，浏览器私钥不导出也不影响。`import_www_session` 优先 `extract_page_guard`（cookie 提取）；无该 cookie 回退发布公钥重签。`bd_ticket_headers` 支持 guard 型（直抄 ree_public_key，无 client-data）+ ECDH 型（私钥派生）。`session.py`/`gateway.import_login` 持久化 `ree_public_key/web_version/web_sign_type`。

## [1.2.64] - 2026-11-12

### Changed
- **BDTicket 产票改造（探针实测复刻）**：imdesktop 流从不 set `bd_ticket_guard_ts_sign_id`（Set-Cookie 只有 reg-store-region 清理 + `bd_ticket_guard_server_data`），原 `build_bd_ticket` 读错键永远产票失败。改为：登录前 `publish_public_key`（写 `bd_ticket_guard_client_data` cookie 发布客户端公钥，缺了它扫码成功但服务端不签发票据）+ confirmed/get_client_cert 后解析响应头 `Bd-Ticket-Guard-Server-Data`（或 Set-Cookie `bd_ticket_guard_server_data`，base64 URL→JSON `{ticket,ts_sign,client_cert,log_id,create_time}`）。`qr.login_by_qrcode` 取码前 `publish_public_key`；`import_www_session` 同样发布公钥 + 解析 Server-Data 产票（供 www 票据生成复用）。

### Fixed
- **只读 4 头两个错误（探针实测）**：`bd_ticket_headers` 的 `bd-ticket-guard-ree-public-key` 应为**客户端公钥**（`get_ree_key(private_key)`，非服务端 `client_cert`）；`web-sign-type` 反了——应为 `1` if client_cert 有 `pub.` 前缀（hmac）else `0`（ecdsa），原 `pub.`→`0` 错。无 `private_key` 返回 `{}`。

## [1.2.63] - 2026-11-11

### Fixed
- **familiar/list `status_code=8`（a_bogus 风控）**：`dashboard.py` 三处 `set_device({"deviceId": dev, "installId": "0", "guid": "0"})` 硬编码 `guid="0"` 覆盖 `__init__` 的随机 guid（`random_desktop_hex(32)`）→ `awemeim_guid=0` 进 a_bogus 签名，抖音现校验 guid 不能为 "0" → 签名无效 `status_code=8`（旧版接受 "0"）。修复：只设 `deviceId`，`guid` 保留随机 32 位 hex（`install_id` 默认 "0"，若仍风控再提有效 iid）。

## [1.2.62] - 2026-11-11

### Fixed
- **刷新二维码只能生成一次**：`SubprocessGateway.login` 开头 `if self._logging_in: 返回"已有登录进行中"`——第二次点刷新被拦，页面永远停在第一个二维码；`gateway.py`（worker）用 `_login_lock` 非阻塞 acquire 同样拦截。修复：`_kick_login` 保存登录任务、刷新时 cancel 旧任务；两个 `login` 用代次计数（刷新时强制停止当前接收器重新开始；被 cancel 的旧任务 finally 因代次不等不覆盖新任务的 `_logging_in`/锁）；`except asyncio.CancelledError: raise` 透传取消。

## [1.2.61] - 2026-11-11

### Fixed
- **登出漏清 `worker_config.json` 致重载自动登录**：登出只清了 3 处（session.json、内存 dict、AstrBot 主配置），漏 `_write_config()` → `worker_config.json` 仍留旧 `douyin_cookies`；重载时新 worker 读它自动登录。且 `save_config()` 用 revision 乐观锁（登出后 worker 自动登录写更高 revision → 清空被跳过不提交）。修复：`subprocess_gateway.logout` 补调 `_write_config()` 强制清空 `worker_config.json`，不依赖 revision 机制。

## [1.2.60] - 2026-11-11

### Fixed
- **inprocess 网关 `alemonjs_www` 不生效**：`subprocess_gateway` 有 `alemonjs_www` 分支（www 扫码产票），但 `gateway.py`（inprocess）没有，`alemonjs_www` 落 `else` → vendored `qrcode_login`（不产票）。修复：`gateway.py` 补 `alemonjs_www` 分支（与 subprocess 对称），登录后同步票据（ticket/ts_sign/private_key/client_cert/server_cert）到运行态 `_auth`。
- **移除 `alemonjs_node` 死选项**：commit `7117950` 已删 Node 桥接代码，但 `store.js` SELECTS 还留着 `alemonjs_node` 选项，选中后落 `else`（与 `douyin_spider` 同）误导用户。移除。

## [1.2.59] - 2026-11-11

### Fixed
- **保存失败：Vue Proxy 无法 structured clone**（`请求失败: Failed to execute 'postMessage'...could not be cloned`）：`ConfigTab.pick()` 从 `store.cfg` 取的对象/数组字段是 Vue 响应式 Proxy（`sources`/`routes` 等），`postMessage` structured clone 无法克隆 Proxy → 保存永远失败。修复：`pick()` 用 `JSON.parse(JSON.stringify(...))` 深拷贝剥离 Proxy（治本）+ `saveConfig` 入口统一克隆兜底（防其他调用方踩坑）。

## [1.2.58] - 2026-11-11

### Fixed
- **bridge 失败被吞**（`apiPostBody` catch 返回 `{}`，`saveConfig` 再弹"保存失败"，真实错误被掩盖）：`apiGet`/`apiPost`/`apiPostBody` catch 统一返回 `{ok:false, detail:'请求失败: ...'}`（不再 swallow 成 `{}`；apiGet/apiPost 保留 toast，apiPostBody 不 toast 由调用方弹）；`saveConfig` 改 `toast(d.ok ? '已保存' : (d.detail || '保存失败'))`——失败弹真实错误可见。

## [1.2.57] - 2026-11-11

### Fixed
- **`_diagnose_config` 读盘 BOM 误判**：AstrBot `save_config` 写盘是 `utf-8-sig`（带 BOM），`_diagnose_config` 用 `utf-8` 读 config → `Unexpected UTF-8 BOM` → `disk_routes=-2` 误判"解析失败"（只影响诊断日志显示，不影响保存）。读改用 `utf-8-sig`。

## [1.2.56] - 2026-11-11

### Fixed
- **登出写回 AstrBot 主配置文件**（内存 dict 与主配置文件是两份，登出只清内存那份）：`subprocess_gateway.logout` 清 `self._config` 三键后**没写回主配置**——`build_gateway` 的 subprocess 分支原不传 `config_obj`（`SubprocessGateway(config)`），AstrBot 主配置文件里的 `douyin_cookies` 还在 → 更新插件 terminate/load 从主配置读回自动登录。现：`build_gateway` subprocess 分支传 `config_obj`；`SubprocessGateway.__init__` 存 `_config_obj`；`logout` 清 `self._config` + `_config_obj` 三键并 `save_config()` 落盘。

## [1.2.55] - 2026-11-11

### Fixed
- **`save_config` 失败诊断**（用户"保存失败"但日志空）：`dashboard.config_set` 的 `save_config()` except 之前只返回 `detail` 不打 `[dyf]` 日志——现打 `[dyf] save_config 异常: {e!r} config_path={...}`（带异常详情 + `config_path` 空/权限判断），`detail` 也带 `config_path`——定位是 `config_path` 空/权限不足还是 JSON 序列化失败。

## [1.2.54] - 2026-11-11

### Added
- **登录后端变更日志**：`dashboard.config_set` 保存配置时若 `login_backend` 值变化，打 `[dyf] 登录后端变更: 旧 -> 新（需重载插件生效，重载后登录卡片显示生效值）`——改设置页选项后日志立即可见变更。

## [1.2.53] - 2026-11-11

### Fixed
- **父进程登出清 AstrBot 配置**（用户登出走 `subprocess_gateway.logout`，与 worker `gateway.logout` 不同步）：`subprocess_gateway.logout` 只 `session.clear()`，没清 `self._config` 的 `douyin_cookies/self_uid/device_id`——`_write_config:106` 保留 config 里的 `douyin_cookies` → worker 重启读它自动登录（更新插件触发重启 → 自动登录回去）。现在父进程登出同步清 `self._config` 三键（与 `gateway.logout` 1.2.43 保持一致，两处都清）。

## [1.2.52] - 2026-11-11

### Added
- **登录卡片显示当前登录后端**：`dashboard.status` 加 `login_backend_active`（gateway 运行时实际生效值，与配置页 `login_backend` 区分）；OverviewTab pills 加「登录后端」——显示生效值 + 友好名（`@alemonjs/douyin`/`www 扫码（自动产票）`/`Node 桥接`/`旧 vendored`）；若生效值 ≠ 配置值显示「配置未生效，需重载插件」（黄色告警）——改设置页选项后立刻看清是否生效。

## [1.2.51] - 2026-11-11

### Added
- **`login_backend` 前端加 `alemonjs_www` 选项**（设置页可切 www 产票——原前端缺选项，后端 1.2.50 已支持但无法配置）。
- **票据缺失软失败提示**：`dashboard.friends` 无 `ts_sign` 时返回 `detail`（"未配置 BDTicket（仅显示互关 familiar）——请用 alemonjs_www 登录或好友页「导入 Cookie」"）；有票据但 following/follower 失败时透出 `http.www_errors`（`fetch_contact_lists` 记录到 `http.www_errors`）——不再静默空，界面可见。

## [1.2.50] - 2026-11-11

### Added
- **www 扫码登录（自动产票）**：新增登录后端 `alemonjs_www`——复用 vendored DouYin_Spider 链（`bootstrap_auth` 取码前写 `bd_ticket_guard_client_data` cookie（公钥交服务端）+ `apply_ticket_guard` 每跳解析响应头 `bd-ticket-guard-server-data` → ticket/ts_sign/client_cert）；`www_login.py`（vendored DYLoginApi.qrcode_login + on_qrcode 转 PNG data URL）；`AlemonjsResult` 加 `ticket`；`subprocess_gateway.login` 加 `alemonjs_www` 分支（存 ticket/ts_sign/private_key/client_cert 到 session）；`_conf_schema.json` `login_backend` 加 `alemonjs_www` 选项。**IM/WS 保持 imdesktop**（此登录只产票，不切 WS）。

### Notes
- imdesktop 扫码（alemonjs）不产票据，仅 familiar 可用；要关注/粉丝/回关走 `alemonjs_www`（www 扫码，响应头产票）。
- 切换 `login_backend=alemonjs_www` 后自测：www 扫码 → 确认 `session.json` 有 `ticket/ts_sign/client_cert/private_key` → following/follower 通。

## [1.2.49] - 2026-11-11

### Fixed
- **`contact._fetch_www_user_list` query 校准**（following/follower 走通）：`max_time` 用**毫秒**（原秒，抖音要毫秒）；query 补全 9 个缺失参数（`device_platform=webapp`/`aid=6383`/`channel=channel_pc_web`/`offset=0`/`min_time=0`/`gps_access=0`/`address_book_access=0`/`is_top=1`/`pc_client_type=1`）——原缺参直接 `status_code=8`（a_bogus 风控）。

## [1.2.48] - 2026-11-11

### Fixed
- **BDTicket 4 头/数据流修正**（手动导入票据走通后的校准）：
  - `bd_ticket_headers`：`ree-public-key` 改用 `client_cert`（去 `pub.` 前缀，原用私钥算公钥）；`web-sign-type` 修正（`pub.` 前缀→`0` ecdsa，原反了）；无 `ts_sign/client_cert` 返回 `{}`（无私钥也能带 4 头，只读列表用 client_cert 不用私钥）；
  - `session.load_bd_ticket` 补 `ticket` 字段；
  - `http._apply_bd_ticket` 去掉 `private_key` 强制（4 头用 ts_sign/client_cert）；
  - `contact._fetch_www_user_list`：query 加 `max_time=当前时间戳` + `source_type=1`（防"推荐"分支空）；响应字段改 `followings`/`followers`（原读 `user_list` 错）；
  - `dashboard.friends`：**uid 从 profile 拿**（原用 `uid_tt` 加密值当 uid 是 bug，直接导致 following 空），profile 失败才 fallback `auth.uid`，绝不读 `uid_tt`。

### Notes
- 私钥只回关（写接口 `bd-ticket-guard-client-data`）要；4 头只读不用私钥。
- 票据有生命周期，过期需重新登录拿；`cookie + private_key` 敏感不入 git。

## [1.2.47] - 2026-11-11

### Added
- **手动网页 Cookie 导入**（BDTicket 兜底，票据真源是 www 登录响应头 `bd-ticket-guard-server-data`，imdesktop 扫码不产生）：`bd_ticket.import_www_session`（校验 sessionid → 从 cookie 解析 `bd_ticket_guard_ts_sign_id`（浏览器登录后写入）→ `build_bd_ticket`（fetch_server_cert + 生成私钥/证书）；也可直接补填完整票据 ts_sign/private_key/client_cert/server_cert）；`gateway.import_login`（写配置/session + 重启 worker）；dashboard 加 `douyin_dm_mover/import_cookies`（POST）；前端好友页加「导入 Cookie」弹窗（cookie_str + 可选票据字段）。

## [1.2.46] - 2026-11-11

### Fixed
- **登出断连（`logout` 没真正停 receiver）**：`logout()` `self._stop_receiver()` 没 `await`（receiver 还在收消息，消费循环处理时 `_enrich_video` 访问已被置 None 的 `self._auth.cookie_str` → `'NoneType' object has no attribute 'cookie_str'`）；改 `await self._stop_receiver()`；`login()` 同样漏 await 一并补上。
- **`_enrich_video` 兜底**：开头 `if self._auth is None: return`（即使队列有残留，不再崩）。

## [1.2.45] - 2026-11-11

### Added
- **响应头诊断**（找 `bd-ticket-guard-server-data`——ts_sign 真源）：登录 confirmed 响应头打 `[dyf] LOGIN_HEADERS: {...}`（`check_qrconnect`，仅 confirmed 时）；`fetch_server_cert` 打 `[dyf] CERT_HEADERS: {...}`——看哪个响应头带 `bd-ticket-guard-server-data`（base64 JSON → `["ts_sign"]`），据此改 `build_bd_ticket` 取 ts_sign。

## [1.2.44] - 2026-11-11

### Fixed
- **BDTicket 建票据顺序**（@alemonjs 扫码本身不产生 `bd_ticket_guard_ts_sign_id`，ts_sign 来自 `get_client_cert` 响应 Set-Cookie）：`build_bd_ticket` 改为**先调 `fetch_server_cert`**（触发 set-cookie 并 merge 进 jar）**再读 ts_sign**；cookie 未 set 票据返回 `{"error": "get_client_cert 未 set bd_ticket_guard_ts_sign_id"}`（不再提前返回 `{}` 连证书都不调）；`qr._session_from_confirmed` 只在有 `ts_sign` 时存 `bd_ticket`，`error` 转 `bdTicketError` 供诊断。

## [1.2.43] - 2026-11-11

### Fixed
- **登出清 AstrBot 配置**（重启/更新插件自动恢复登录的根因）：`logout()` 只清了 `session.json`，漏清配置层的 `douyin_cookies/self_uid/device_id`（登录时 `_persist_login_config` 写入 AstrBot 配置并落盘，启动逻辑 `gateway.py:43` 优先读配置的 `douyin_cookies` 重建会话）——登出现在同步清 `self._config` + `config_obj` 并 `save_config`，两路（配置 + session.json）都空，重启不再自动登录；顺带 `self._auth` 置空（避免旧对象持 cookie 致二次登出误判已登录），`logout` 开头用 `getattr(self._auth, "sessionid", None)` 防 `_auth` 为 None。

## [1.2.42] - 2026-11-11

### Added
- **BDTicket 票据移植**（DouYin_Spider `utils/bd_ticket.py` + `builder/header.py:with_bd_readonly`）：新建 `alemonjs_py/bd_ticket.py`（ECDH/HKDF/`get_ree_key`/`get_req_sign`/`ticket_guard_version`/`fetch_server_cert`/`build_bd_ticket`/`bd_ticket_headers`）。
- **登录建票据**：`qr._session_from_confirmed` 登录 confirmed 后从 cookie 取 `bd_ticket_guard_ts_sign_id`（ts_sign）→ `fetch_server_cert`（POST `www.douyin.com/passport/ticket_guard/get_client_cert/`，body `server_data=1,aid=6383` 逗号分隔）→ 生成客户端 P-256 私钥 + 证书（`pub.<b64 公钥点>`）→ session 带 `bd_ticket`。
- **票据持久化**：`AlemonjsResult` 加 `ts_sign/private_key/client_cert/server_cert`；`subprocess_gateway` 登录后塞进 auth；`session.py` save/load 加 `server_cert` + 新增 `load_bd_ticket()`。
- **请求自动加 4 头**：`http.request_raw` 对 `www.douyin.com`/`imdesktop.douyin.com` 且挂有票据时自动加 `bd-ticket-guard-ree-public-key/-version:2/-web-version/-web-sign-type`（`bd_ticket_headers`，无 client-data）；`DouyinHttpPy` 加 `bd_ticket` 属性 + `set_bd_ticket()`。
- **following/follower 接入**：`contact.py` 加 `_fetch_www_user_list`（www `user/following/list/`+`follower/list/`，4 头自动加 + Referer 用户主页）+ `fetch_contact_lists`（familiar 互关 + following 关注 + follower 粉丝，按 uid 去重，familiar 优先）；`dashboard.friends` 改用它并挂票据（uid 取 auth/uid_tt，sec_uid 从 self profile）；`profile.fetch_desktop_self_profile` 加 `sec_uid`；`dashboard.follow` 也挂票据。

### Notes
- **重登录一次**走新流程建证书：登录后 COOKIE_KEYS 应出现 `bd_ticket_guard_ts_sign_id`（cookie 键），票据建成功才有 4 头——follow/following/follower 才能通过风控；若 cookie 无该键则 `build_bd_ticket` 返回 `{}`（不建票据），仅 familiar 可用。

## [1.2.41] - 2026-11-11

### Fixed
- **好友三态字段/判断**（实测：`follow_status=2`（2=已关注，非1）+ `follower_status=1`（他关注我））：`contact.py` 透传改 `follower_status`/`relation_label`（原 `is_following` 不存在）；前端 `stateOf` 改 `fs>=1`（已关注是 1 或 2，不能只判 ===1）+ `follower_status` 判互关——互关显示「互关」（无回关按钮）、未回关显示回关按钮。

### Notes
- **BDTicket 缺失**（COOKIE_KEYS 无 `bd_ticket`）：follow/user（imdesktop 需票据）、following/follower（www 需 bd-ticket-guard）都走不通；只有 familiar/list（a_bogus）可用。需重扫二维码登录（@alemonjs 桌面扫码会建 `bd_ticket`）后 COOKIE_KEYS 出现 `bd_ticket` 再测回关。

## [1.2.40] - 2026-11-11

### Added
- **登录态 cookie 键诊断**：`dashboard.friends` 拉好友前打 `[dyf] COOKIE_KEYS: ...`——看登录态有没有 `bd_ticket_guard`/`__ac_nonce`/`BDticket`，决定 follow/following/follower 能否走通（缺票据则需重扫二维码）。

## [1.2.39] - 2026-11-11

### Fixed
- **follow 404 Janus 根因**：接口改到 `imdesktop.douyin.com/aweme/v1/web/commit/follow/user/`（www 的 `item/follow` 已废弃，Janus 不认）。参数**全在 query**（非 body）：`user_id`/`secUid`（camelCase）/`type`（1 关注 / 0 取关，非 `action`）/`tag=frienddetail`/`verifyFp=verify_{device_id}`；body 空；`Referer: https://imdesktop.douyin.com`；复用 `desktop_rest_base_query`（imdesktop 公共参数含 device_id）。`follow_user`/`unfollow_user` 改用 `followed` bool；dashboard 调用不变（`action==1`→关注）。

## [1.2.38] - 2026-11-11

### Changed
- **REL 诊断聚焦关系字段**：`contact.py` 只打 `follow`/`relation`/`is_` 字段值（去 `cancel`）——不截断，一次拉好友页看每个好友 `follow_status`/`is_following`/`relation` 实际值，定三态映射。

## [1.2.37] - 2026-11-11

### Fixed
- **好友列表漏未回关**：`contact.py` 原 `if u.get("user_canceled"): continue` 把未回关（他关注我、我没关注他，可能 `user_canceled=1`）的滤掉了 → 只显示互关的。放宽为 `user_canceled and follow_status != 0` 才滤（未回关 `follow_status=0` 保留显示）。

### Changed
- **诊断改 REL**：`contact.py` FRIEND_KEYS 改为 `[dyf] REL: ...`（只打 `follow`/`relation`/`is_`/`cancel` 字段值）——一次拉好友页看每个好友 `follow_status`/`user_canceled` 实际值，校准过滤与三态。

## [1.2.36] - 2026-11-11

### Added
- **follow 302 诊断**：`http.py request_raw` 加 `allow_redirects=True` 参数；`follow.py _commit_follow` 改用 `request_raw(..., allow_redirects=False)` + `logger.warning("[dyf] follow status=... location=...")`——不跟随 302，看 `Location` 确认跳向（imdesktop→a_bogus/cookie 问题；passport→缺登录态），定位 404 Janus 根因。

### Notes
- `contact.py` FRIEND_KEYS 诊断已是 `astrbot.api.logger.info`（1.2.35，非 print）；若仍无输出，需好友页 `?refresh=1` 强制重拉（300s 缓存可能挡触发）。

## [1.2.35] - 2026-11-11

### Changed
- **follow 失败日志措辞**：`[dyf] 关注请求失败` → `[dyf] follow 请求失败`（诊断对齐）。
- **好友字段诊断**：`contact.py fetch_friend_list` 循环加 `logger.info("[dyf] FRIEND_KEYS: ...")`——拉一次好友页即输出 familiar/list 真实字段名（看 `follow_status` 是否存在/实际叫什么），定位三态恒 0。

## [1.2.34] - 2026-11-11

### Fixed
- **内部重载清子模块缓存更精准**：`main.py` 顶部 + `_purge_own_modules` 两处清 `sys.modules` 裸名包前缀，改为 `_is_own_module(key)` 精确匹配（`key == 包名 or key.startswith(包名 + '.')`）——不再误清 `dyf_gateway_extra` 等第三方同名前缀；确保内部重载后 `dyf_gateway/*`、`dyf_core/*` 重新 import 新代码。

### Changed
- **follow 失败日志**：`follow.py` except 加 `logger.warning(f"[dyf] 关注请求失败: {e}")`——重载生效验证标记（内部重载后点回关，日志出现新行 = 子模块已换新）。

## [1.2.33] - 2026-11-11

### Fixed
- **回关 404 Janus**：`follow.py` headers 缺 `Referer`/`Origin`——www 登录接口要求完整请求头，缺则 302 重定向到 imdesktop（Janus，不支持 `/aweme/v1/web/...`）→ 404 Unsupported path(Janus)。补 `Referer: https://www.douyin.com/` + `Origin: https://www.douyin.com`。
- **好友回关状态三态**：`contact.py fetch_friend_list` 透传 `follow_status`/`is_following`/`relation`（此前丢弃）；`FriendsTab.vue` 用持久 `follow_status` 判断——`1 && is_following` → 互关、`1` → 已关注（隐藏回关按钮）、`0` → 未回关（显示回关按钮）；`followed` 仅作点完即时乐观更新。

## [1.2.32] - 2026-11-11

### Changed
- **统一查询串拆分**：`store.js` 抽 `_splitQuery(endpoint) -> [path, params]`，`apiGet`/`apiPost`/`apiPostBody` 三处复用——后续新增带查询参数的调用自动拆开（endpoint 不再含 `?`，bridge 校验通过），避免重复踩坑；POST 带查询串时 params 作为 `V.apiPost(path, body, params)` 第三参。

## [1.2.31] - 2026-11-11

### Fixed
- **bridge SDK endpoint invalid**：`apiGet` 把查询串塞进 endpoint（`friends?refresh=1`、`groups?platform_id=...`），astrbot 4.29 `plugin_page_bridge.js` 校验 endpoint 不含 `?`/`://`/`#`/`\` → 抛「Plugin bridge endpoint is invalid」，好友页/群列表整页报错。改 `store.js apiGet`：自动把 `?a=1&b=2` 拆成 `path` + `params` 单独传（`V.apiGet(path, params)`），调用点无需改动。

## [1.2.30] - 2026-11-11

### Added
- **好友页**：新增「好友」tab（侧边栏 + 移动导航，TITLES/Sidebar/MobileNav/App 接入）——`FriendsTab.vue`：搜索框（昵称/备注/UID 子串过滤）+「↻ 刷新」+ 好友列表（昵称/备注/UID/sec_uid）+「回关」按钮（`followFriend`，成功显「已回关」、会话内不重复）；首次进入自动拉取（未加载或缓存超 300s）。

### Changed
- **回关按钮移出来源卡**：`SourceNode.vue` 移除下拉项「回关」按钮（回到纯好友选择），回关操作集中到好友页。

## [1.2.29] - 2026-11-11

### Added
- **回关好友（follow）**：新增 `dyf_gateway/douyin/follow.py`——`follow_user`/`unfollow_user`，走抖音网页版 `POST /aweme/v1/web/commit/item/follow/`（body `to_user_id/sec_user_id/action/source_type` + 网页端参数 + `a_bogus` 签名 + `x-tt-argus:1` + UIFID 预热），复用现有登录态 cookie，零 proto 逆向。
- **API `POST douyin_dm_mover/follow`**：`{uid, sec_uid, action=1关注/2取关}`，未登录/无 cookie 返回 detail。
- **前端来源卡好友下拉「回关」按钮**：点击调 `followFriend`（成功后显示「已回关」，本会话标记不重复）。

### Notes
- 好友 `fetch_friend_list` 已含 `sec_uid`（关注必需）；回关为网页 REST（低于 proto 命令风控风险）。

## [1.2.28] - 2026-11-11

### Added
- **配置项 `log_level`**（下拉 DEBUG/INFO/WARNING/ERROR，默认 INFO）：运行日志页只显示不低于该级别，低于级别隐藏。`LogRing` 加 `min_level`（构造参数 + `set_min_level()`，`emit` 里 `levelno < min_level` 丢弃）；`main.py` 启动读 `cfg.get("log_level","INFO")`。设置页新增「运行」组（`log_level` 下拉）。

### Changed
- **receiver 未知类型 dump 降级**：`proto N:` 调试 dump 由 `info` 改为 `debug`——默认 INFO 下不再显示，设 DEBUG 可临时看全部（含调试 dump）。

## [1.2.27] - 2026-11-11

### Fixed
- **新建来源顶掉旧卡（TopologyFlow）**：`addSource` 固定从 `src1` 起（模块级 `srcSeq`），加载时旧卡 `id` 保留（如 `src1`）→ 新来源 id 冲突被 VueFlow 复用节点顶掉。改为 `while (ids.has('src' + n)) n++` 动态分配唯一 id。

### Changed
- **来源卡常态显示好友下拉（SourceNode）**：`open` 默认 `ref(true)` 且删 `@blur` 关闭——下拉始终展开，搜索框直接过滤，无需先点输入框。
- **刷新按钮**：「↻」→「↻ 刷新」（title「强制重拉好友列表，跳过 300s 缓存」）。
- **搜索匹配**：昵称/备注/UID 子串匹配（`includes`，大小写不敏感，中间几个字也命中）。

前端 Vite 重建，旧哈希清除。

## [1.2.26] - 2026-11-11

### Security
- **TLS 校验收紧**：`vendored/login/**`（builder/auth.py、dy_apis/login_api.py、utils/{http_client,dy_util,dtrait,bd_ticket,mstoken}.py）及 `login/mfa.py` 全部 `verify=False` → `verify=True`（26 处），不再绕过证书校验；`vendored/login` 为无 import 引用的第三方遗留代码，收紧仅消隐患，登录/接收/转发主链路不受影响。

### Changed
- **持久化目录收敛**：`DEFAULT_DATA_DIR` 由 `data/dyf` 改为 `data/plugin_data/douyin_dm_mover`，`gateway/subprocess_gateway/worker/forward_manager` 的 `_data_dir` 缺失兜底统一引用 `DEFAULT_DATA_DIR`（不再各自硬编码 `data/dyf`）；`main.py` 迁移源固定旧路径字面量 `data/dyf`（不随常量漂移），保证旧登录态仍能迁移到新目录。

## [1.2.25] - 2026-11-11

### Fixed
- **安装失败 `No module named 'dyf_gateway.douyin.login.alemonjs'`**：`alemonjs_py_login.py` 仍 `from .alemonjs import AlemonjsResult`（模块已于 1.2.20 删除）→ 安装后 import 链 `gateway → alemons_py_login → .alemonjs` 崩溃。改为内联 `AlemonjsResult` dataclass（cookie_str/uid/device_id/user_data/profile），彻底去掉已删模块引用。

## [1.2.24] - 2026-11-11

### Changed
- **来源卡重写**：删「最近发石者」列（只显示抖音好友）；加搜索框（昵称/备注/UID 即时过滤）+ 好友下拉（点击选中写 uid+nickname+实时保存）+「↻ 刷新」强制重拉（`?refresh=1` 跳 300s 缓存）+ 聚焦搜索框时好友空或距上次拉取超 30s 自动强制重拉（`friendsLoadedAt`）。`store.friendsLoadedAt`、`loadFriends` 成功写时间戳；style.css 加 `.src-dropwrap/.src-search/.src-drop` 下拉样式。前端 Vite 重建，旧哈希清除。

## [1.2.23] - 2026-11-11

### Fixed
- **总览「搬运」多条重复**：`forward_manager.handle` 的 `add_record` 在 media 分批循环内——图集多图 > `max_media_per_batch` 分批转发，每批一条记录（type/peer/target 相同）。`add_record` 移到 batches 循环外（每 target 一条，合并批结果：`ok=target_ok>0`、`error` 合并）；全局 `ok_count`/`fail_count` 保留（delivery 收口）。
- （`add_sender` 去重后已修于 1.2.21，总览「发石者」随同归正。）

## [1.2.22] - 2026-11-11

### Fixed
- **FloatLog 拖拽触屏失效**：`FloatLog.vue` 只监听鼠标事件（`mousedown`/`mousemove`/`mouseup`），手机触摸触发 `touch*` 不响应——胶囊与展开面板头部无法拖动。改为 **Pointer Events**（`pointerdown`/`pointermove`/`pointerup`，`clientX/clientY` 通用，统一鼠标+触屏+笔）；`.fl-head` 加 `touch-action:none`（`.fl-ball` 已有）防触摸拖动时页面滚动抢事件。前端 Vite 重建，旧哈希产物清除。

## [1.2.21] - 2026-11-11

### Fixed
- **发石者明细两份/转发一份**：`forward_manager.handle` 的 `add_sender` 在去重检查之前——抖音推两帧（视频卡/图集，server_message_id 不同）两条都记录明细、第二条被去重拦（转发一次）。`add_sender` 移到去重检查之后：被去重拦的帧不记录，明细一份、转发一份。

## [1.2.20] - 2026-11-11

### Removed
- **Node 桥接登录后端（默认已不走）**：删 `login/alemonjs.py` + `alemonjs_bridge.mjs` + 根 `package.json`/`package-lock.json`（@alemonjs/douyin Node 依赖，仅显式 `login_backend=alemonjs_node` 用，默认纯 Python 移植）。同步删 `gateway.py`/`subprocess_gateway.py` 的 `AlemonjsLogin` import + `alemonjs_node` 分支 + `install_login_backend` 方法；`dashboard.py` 删 `install-alemonjs` 路由 + `install_alemonjs` + `_alemonjs_installed` + status 字段；`README.md` 登录后端改默认纯 Python（无 Node 依赖）；`_conf_schema.json` `login_backend` 去掉 Node hint（选项收窄 alemonjs 纯 Python / douyin_spider）。

## [1.2.19] - 2026-11-11

### Changed
- **77/110 分享分支加 share_item_id 守卫**：无 `share_item_id` 落 OTHER（dump 待分类，不空转发）——110 实测带 `share_item_id`（作品分享，`content={}` + proto9 `a:share_item_id` + 详情拉 `/video/` 或 `/note/`），无 si 可能是新类型/命令层，不误转。

## [1.2.18] - 2026-11-11

### Changed
- **未知类型 dump 收敛**：`receiver._handle_frame` 的 `[dyf] proto N: ...` 仅对真正未知类型（非 7/8/27/5/17/50001/50002/77/110）dump——已处理类型（77/110 图集/作品分享、50002 更新扩展）不再 dump，减少噪音；未知类型仍保留（发现新分享类型用）。

## [1.2.17] - 2026-11-11

### Added
- **新版作品分享类型 110 支持**：`_classify` 加 110（与 77 同分支，带 `share_item_id`）——此前 110 落 OTHER 转发空。

### Changed
- **`_enrich_video` 的 `is_album` 由详情判定**：`detail.images` 非空即图集（`/note/`），否则视频（`/video/`）——110 视频/图集链接自动正确。
- **`_classify` 77/110 不再预拼链接**（text="分享"），`_enrich_video` 统一拼正确链接（`/note/` 或 `/video/`），desc 空时也补链接。

## [1.2.16] - 2026-11-11

### Fixed
- **图集详情 IndexError：list index out of range**：`_p_bit_rates` 空 `bit_rate`（图集详情无 `video`/`bit_rate=[]`）→ `bit_rates[0]` 越界；`parse_video_info` 空 `urls` → `video_url, *backup_urls` unpack 失败（`fetch_aweme_detail` except 不捕获 IndexError → 整帧异常丢弃）。加两处守卫：`bit_rate` 空返回 `([],0,0)`；`urls` 空返回空 `video_url`（图集只有 images，无播放直链）。`_p_play_addr` 用 `.get` 防御。

## [1.2.15] - 2026-11-11

### Fixed
- **详情接口 Argus 403（Uifid Not Found）**：www.douyin.com 详情被 Argus 网关拦——缺匿名设备标识。加 `x-tt-argus: 1` 头（网关基础校验当前不校验取值）+ `_ensure_web_identity` 预热：首次 GET `https://www.douyin.com/` 让服务端签发 UIFID/UIFID_TEMP/ttwid 设备 cookie（幂等、进程内一次、失败不致命）。详情请求带该头 + jar 设备 cookie。

## [1.2.14] - 2026-11-11

### Changed
- **详情接口切 www.douyin.com（公开、游客可访问）**：`DETAIL_URL` imdesktop → `www.douyin.com/aweme/v1/web/aweme/detail/`；query 改用网页端参数 `_web_detail_query`（24 项，对齐 ParseHub `fetch_one_video`：aid=6383、device_platform=webapp、浏览器指纹等）；a_bogus 签名保留（www 有效）。登录态零改动（内容详情独立走 www）。
- **images 兜底**：`image_post_info.images`（新版图集格式）+ `images` 两处提取。
- **desc 兜底**：`desc` 空时试 `text`/`title`。

### Added
- **`gateway._enrich_video` 失败日志**：`detail.get("error")` 时打 `[dyf] 详情拉取失败 {item_id}: {error}`（不再静默空，可定位 www 接口风控/拒绝原因）。

## [1.2.13] - 2026-11-10

### Fixed
- **视频简介发两遍**：`_enrich_video` 的 `if desc:` 加 `and desc not in msg.text`——详情 desc 与视频卡 content_title 相同（都是简介）时不再追加，text 保持 `简介\n链接`。
- **图集发两遍（去重失效）**：`_dedup_key` 的 IMAGE 分支先按 `album:{share_item_id}` 去重（抖音推两帧、`media_urls` 可能未填充时两帧 message_id 不同拦不住），有 share_item_id 即按图集 id 去重，否则回退内容指纹/message_id。

## [1.2.12] - 2026-11-10

### Fixed
- **阻断 1（alemonjs 登录同步 requests 阻塞事件循环）**：`alemonjs_py_login.qrcode_login_async` 的 `get_qrcode` 与 `alemonjs_py/qr.py` 的 `check_qrconnect`/`send_qr_mfa_code`/`validate_qr_mfa_code`（poll_qr_confirm / _up_sms_mfa_flow 内）全部包 `asyncio.to_thread`，不再阻塞事件循环。
- **阻断 2（set_self_uid 同步 urlopen）**：`SelfIdentityResolver.resolve_async` 改为 `await asyncio.to_thread(self.resolve, auth)`（整段含 urlopen 放线程）；`DouyinGateway.set_self_uid` 改 async（await resolve_async）；`MessageGateway` 基类加 async `set_self_uid` 默认 no-op、`SubprocessGateway.set_self_uid` 改 async；`main.py` `/dyf uid` 调用处 `await`。
- **次要 1**：`worker.py` 删冗余 `logging.basicConfig`（子进程日志走 astrbot.api logger）。
- **次要 2**：`requirements.txt` 删 `loguru>=0.7.0`（无实际 import，仅注释/文档提及）。

## [1.2.11] - 2026-11-10

### Fixed
- **路由页来源/目标卡不保留**：`_conf_schema.json` 缺 `custom_sources`/`custom_targets`/`simple_targets`/`advanced_target_cards`/`float_log_enabled`——AstrBot `check_config_integrity` 读盘时删这些 schema 之外的磁盘键，重载后来源/目标卡与连线（`pos`/连接关系在卡内）清空。已补全 5 键（list/bool），设备更新重启后不再删，来源/目标卡及布局恢复。

## [1.2.10] - 2026-11-10

### Added
- **77（图集分享）转发**：`receiver._extract_share_item_id` 从 `proto 9` 找 `a:share_item_id`（图集 id）；`converter._classify` 加 77 分支（`IM_SHARE_PHOTOS` → `IMAGE`，文本 `图集分享\n/note/` 链接，card 带 share_item_id）；`fetch_aweme_detail` 补 `images`（图集图片 url_list）；`gateway` 放宽 enrich 条件（IMAGE+share_item_id 也补详情）、itemId 取 share_item_id、图集用 `/note` 链接 + 填 images。
- **50002 跳过**：`MESSAGE_TYPE_UPDATE_MESSAGE_EXT` 非独立媒体，`_SKIP_TYPES={50001,50002}`（converter 层再拦一道）。

## [1.2.9] - 2026-11-10

### Fixed
- **路由丢失根因**：`_conf_schema.json` 从未定义 `routes`——AstrBot `check_config_integrity` 读盘时把磁盘 config 里 schema 之外的键（`routes`）删掉，重载后路由页读空（`disk_routes=-2` / `runtime_routes=0`）。已补 `"routes": {"type": "list", "default": []}`；设备更新插件重启后 `check_config_integrity` 不再删磁盘 routes。

## [1.2.8] - 2026-11-10

### Changed
- **未知类型 dump 去截断**：`receiver._handle_frame` 的 `[dyf] proto N: ...` 从 `str(_fv)[:150]` 改全长 `_fv!s`——77（分享图集）的 `proto 9`（`a:xxx` 嵌套，含 `itemId`）完整可见，供定位图集 itemId 字段。

### Added
- **50002 跳过**：`MESSAGE_TYPE_UPDATE_MESSAGE_EXT = 50002`（douyin-im/DouYin_Spider 均不视作视频消息，是消息更新扩展）与 50001 一起跳过，不再 dump/误转。

## [1.2.7] - 2026-11-10

### Fixed
- **AstrBot 官方审查日志规范合规**：全插件统一改用 `from astrbot.api import logger`（子进程经 stdout 协议回传日志）——`dyf_core/logs.py`（loguru sink → `logging.Handler` 挂 astrbot.api.logger）、`dyf_gateway/douyin/self_uid.py` 与 `worker.py`（`logging.getLogger` → astrbot.api.logger）、`vendored/login/dy_apis/login_api.py`（loguru → astrbot.api.logger）。
- **self_uid 同步阻塞网络 I/O**：`SelfIdentityResolver` 新增 `resolve_async`（`urllib.request.urlopen` 兜底经 `asyncio.to_thread`）；`gateway._apply_session_or_config` 改 async，启动路径用 `await resolve_async`，不再阻塞事件循环。同步 `resolve` 保留（子进程 worker / set_self_uid 同步上下文用）。

## [1.2.6] - 2026-11-10

### Fixed
- **图片合集/未知类型帧全部丢弃（`frame decode error: 0` 根因）**：`receiver._handle_frame` 的 dump 分支误把已是 dict 的 `msg_body` 传给 `decode_fields`（期望 bytes）→ `_read_varint` 取 `data[0]` 抛 `KeyError: 0` → 整帧被丢弃（77/50002 从未转发）。改为直接 `msg_body.items()`——未知类型帧不再崩，且 dump 出 77/50002 字段（图片 URL 位置）供补 `_classify`。

## [1.2.5] - 2026-11-10

### Added
- **配置落盘/读回特征诊断日志**：`config_set` 保存后与 `_do_reload` 完成后打 `[dyf] 配置诊断(落盘后/重载后): schema_routes=... disk=... disk_routes=... runtime_routes=...`——自动对比「schema 是否含 routes / 落盘文件实际 routes / 运行时 routes」，免手动翻文件定位路由丢失（disk 无 routes → 落盘问题；disk 有但 runtime 空 → schema 删键）。

## [1.2.4] - 2026-11-10

### Fixed
- **浮窗串台（其它插件加载失败文案）**：`_do_reload` 的 `sm.reload` 错误信息被 AstrBot 聚合所有 failed 插件——只关注本插件（`douyin_dm_mover` in err 才 error），其它插件失败改 warning 注明无关，不再串进浮窗。

## [1.2.3] - 2026-11-10

### Changed
- **帧解码错误带完整栈**：`receiver._on_message` 的 `except` 打 `traceback.format_exc()`（`frame decode error: 0` 只见 `0`，加栈定位 `_handle_frame` 内抛的 `ValueError("0")`/`IndexError` 源头）。

## [1.2.2] - 2026-11-10

### Fixed
- **更新路由后「无匹配路由 VIDEO_CARD」**：`config_set` 更新 `routes` 后即时重建 `ForwardManager.router`（此前 router 只在 `__init__` 建一次，更新路由目标不生效——`RouteResolver` 里空 target 被过滤 → 无匹配路由）。
- **视频详情 `desc_len=0`**：`_enrich_video` 的 desc 为空时用视频卡自带标题（`content_title`/`title`）兜底，不再正文缺失。

## [1.2.1] - 2026-11-10

### Fixed
- **重载卡死（join 阻塞事件循环）**：`gateway._stop_receiver` 改 async，`thread.join` 用 `asyncio.to_thread`（不再同步阻塞事件循环 + 阻塞 `sm.reload` 的 `_pm_lock`）；`gateway.stop` `await` 之。多次重载不再累积卡死。
- **重载超时保护**：`dashboard._do_reload` 的 `sm.reload` 加 `asyncio.wait_for(..., 30)`，超时打日志（提示可能卡在 terminate/load），不再永久挂起。

## [1.2.0] - 2026-11-10

### Added
- **视频详情规范化（摘取 ParseHub）**：`video.py` 内嵌 ParseHub 的 `parse_video_info`/`remove_video_watermark`（MIT，Copyright 2024 梓澪）——去水印（playwm→play）、bit_rate 编码过滤（bytevc1）回退、宽高提取；`fetch_aweme_detail` 补 `play_url`/`backup_urls`/`width`/`height`/`duration`，封面优先用 `thumb_url`（取 url_list 末位）。README/LICENSE 注明来源与 MIT 许可。

## [1.1.2] - 2026-11-10

### Fixed
- **好友列表/档案 status_code=8（签名失败）**：`contact.fetch_friend_list`（familiar/list）与 `profile.fetch_desktop_self_profile` 补 `a_bogus` 签名（`generate_jumpbyte_abogus`，同 `video.fetch_aweme_detail` 路径）——桌面 REST 需签名，无签名返回 `status_code=8`。

## [1.1.1] - 2026-11-10

### Fixed
- **安装报错「不受支持的配置类型 number」**：`_conf_schema.json` 的 `max_media_per_batch`、`retry_interval_seconds`、`retry_max_attempts` 类型 `number` 改为 `int`（AstrBot 支持集为 `int/float/bool/string/text/list/file/object/template_list/dict`，不含 `number`），安装校验通过。

## [1.1.0] - 2026-11-10

### Added
- **media 分批转发**：图集按 `max_media_per_batch`（默认 9，0=不分批）分批发送，正文/卡片只进第一批，某批失败即停（不重发部分成功）。
- **重试次数上限**：`retry_max_attempts`（默认 5），超限丢弃失败消息（防无限重试）；`RetryManager` 内存态计数。

### Changed
- **delivery 失败记账收口**：发送循环统计成功/失败数，`ok() == 至少一成功`——全失败才 `AlertService.notify` 告警（到告警目标），部分成功只记日志不误报。
- **失败提示反馈**：`AlertService.notify` 通用业务反馈（转发全失败提示到告警目标；未配置则仅日志）。

## [1.0.0] - 2026-11-10

### Changed
- **正式发布**：主版本升至 1.0.0（登录/转发/路由/信息卡片/去重/限流/重试/配置台链路已验证可用，从开发期 0.x 转入正式）。

## [0.63.0] - 2026-11-10

### Fixed
- **视频卡重复转发**：去重 key 从 `message_id` 改为作品 `itemId`（`video:{itemId}`）——抖音 WS 同一视频推两帧（`server_message_id` 不同、conv 一标准一纯数字），key 不同导致转两遍；同视频窗口内只转一次。
- **图集重复转发**：`IMAGE` 去重 key 改用内容指纹（`img:md5(排序 media_urls)`）——两帧图集 url 相同 → 同 key 拦截。

## [0.62.0] - 2026-11-10

### Added
- **信息卡片图渲染**：借鉴 nonebot-plugin-parsehub 的 `card/`（App Store「Today」风格）——视频/图集转发时渲染一张卡图（封面按比例裁切聚焦 28% + 竖直渐变遮罩 + 平台名「抖音」+ 标题 + 类型标签），替代纯文本/裸图转发；新增 `dyf_core/card.py`（纯 Pillow，渐变遮罩不用 numpy），`message_builder.build_chain` 支持 `card_image` 替换首媒体，`forward_manager` 在消费循环 `asyncio.to_thread` 同步渲染。
- **card_enabled 配置**：转发开关（默认开）；无中文字体或渲染失败自动退回文本转发（`card.available()` 探测）。metadata 依赖加 `pillow>=10.0.0`；schema/前端设置页加 `card_enabled`。

## [0.61.0] - 2026-11-10

### Fixed
- **视频卡标题未显示**：`converter._classify` 的 title 提取加 `content_title` 优先（视频卡 content 无 `title`/`desc`，实际字段是 `content_title`，如 `#恋爱技巧`），转发显示真实卡内标题而非默认「抖音视频」（不依赖 `aweme/detail`）。

## [0.60.0] - 2026-11-10

### Fixed
- **图片合集 77 崩溃（content 为 `"0"`）**：`receiver._handle_frame` 的 `content_json` 解析改为 `json.loads(content)` 成功但非 dict（如 `json.loads("0")=0`）时置 `{}`，避免 converter `content.get()` 抛异常导致 `frame decode error: 0`。
- **视频详情两层嵌套**：`video.fetch_aweme_detail` 响应为 `{"data":{"aweme_detail":{...}}}` 时，先取顶层 `aweme_detail`，无则进 `data` 再取 `aweme_detail`（原 `or data.get("data")` 拿到包装 dict 导致 `desc_len=0 cover=无`）。
- **纯数字短 id conv peer 兜底**：`converter.convert` 的 `resolve_peer` 失败（conv 为纯数字短 id 如 `7569533068915081774`）且 `sender != self_uid` 时，peer_id 兜底用 `str(sender)`，转发不再 `peer=None`。

## [0.59.0] - 2026-11-10

### Fixed
- **视频卡转发崩溃（requests 响应属性误用）**：`alemonjs_py/http.py:254` 用 `resp.status`（`requests.Response` 无此属性）改为 `resp.status_code`。此前视频详情/封面接口返回非 2xx（403 防盗链）时抛 `AttributeError`（不在 `fetch_aweme_detail` 捕获元组内）→ 崩到 listener 的「处理消息异常」。修复后非 2xx 走 `RuntimeError("HTTP <code> ...")`，被 `fetch_aweme_detail:44` 捕获返回 error dict，`_enrich_video` 不崩（标题+链接照发，封面缺失）。

## [0.58.0] - 2026-11-10

### Added
- **未知消息 proto 字段 dump**：`receiver._handle_frame` 对非已知 msg_type（50002/77 分享卡等）临时 dump `decode_fields(msg_body)` 每字段（`[dyf] proto {fn}: {str(v)[:150]}`），供获取 proto 未解析字段的完整样本（含嵌套 bytes），定位 50002/77 数据后修复。

## [0.57.0] - 2026-11-10

### Fixed
- **浮窗日志滚动保持相对位置**：新日志在顶部，滚动不再自动滚底——在顶部则保持顶部看最新，已滚动则按 `scrollHeight` 增量补偿 `scrollTop`（视觉内容不跳动）。

## [0.56.0] - 2026-11-10

### Changed
- **处理消息异常带上下文**：`listener.consume_messages` 异常日志改为 `[dyf] 处理消息异常: {Type}: {e} raw={msg.raw[:500]}`（此前仅固定文案无异常详情），handle 抛错时能直接看到异常类型 + 消息完整原始字段（含 77 分享卡数据）。

## [0.55.0] - 2026-11-10

### Changed
- **未知消息诊断升级为完整 raw dump**：非白名单消息（如视频分享卡 77、图片合集）日志改为 `[dyf] raw full: {json.dumps(raw)[:500]}`，含全部字段（itemId/标题/封面/sender/conv），供定位 77 content 实际位置与 peer 解析。

## [0.54.0] - 2026-11-10

### Fixed
- **发送者昵称回填（remark_name 优先）**：`_on_raw_message` convert 后，若 `peer_name` 仍为 uid（文本消息 content 无 name），用 `_lookup_friend_name(peer_id)` 从好友缓存（`friends_cache.json`，`remark_name` 优先 fallback `nickname`）回填——文本/视频消息 header 显示好友备注/昵称，不再裸 uid；好友不在列表保持 uid。

## [0.53.0] - 2026-11-10

### Added
- **图片合集/未知消息临时诊断**：`converter.convert` 对非白名单消息（`MessageType.OTHER`，图片合集/链接/分享候选）记录 `[dyf] raw: msg_type/conv/content(前200)`，供复现后确定真实 msg_type、多图结构与 conversation_id 字段，再精准修复 `_classify`/`resolve_peer`。

## [0.52.0] - 2026-11-10

### Fixed
- **正文紧贴 header**：`build_chain` 正文前加换行（`Plain("\n"+body)`），AstrBot 拼接多个 Plain 无换行，正文不再显示为 `header1`（如 `· 17:061`）。
- **发送者昵称显示 uid**：`converter` 昵称回退链改为 `content.name/nick_name → nickname_provider(sender)（查好友缓存）→ peer_id`；gateway 提供 `_lookup_nickname`（查 `_friends`）。不再裸显示 uid。
- **重启后来源/目标卡丢失**：`_conf_schema.json` 追加 `custom_sources`/`custom_targets`/`simple_targets`（`type:"list"`），AstrBot `check_config_integrity` 不再删除 schema 未声明的运行时字段。

## [0.51.0] - 2026-11-10

### Fixed
- **发送失败原因空白**：`message_sender.send` 用 `err = str(e) or type(e).__name__`——异常 `str(e)` 为空时至少暴露异常类型，日志/重试队列不再空白。
- **日志自动清空（重载重建）**：`LogRing` 落盘持久化（`data/<插件>/logs.jsonl` JSONL，append + 启动加载最近 maxlen 条，>2MB 重写截断，clear 截断文件）——插件自动重载不再清空日志，重载后恢复最近 200 条。

## [0.50.0] - 2026-11-10

### Fixed
- **心跳文本帧解码错误**：`_handle_frame` 开头按类型分流——`isinstance(message, str)` 时心跳应答 `'hi'`/`'ok'` 直接返回（非业务），其它文本帧仅记录 info；不再被 `decode_fields` 按 protobuf varint 解码导致 `str & int` TypeError（此前每 15s 报 frame decode error，心跳保活形同失效）。

## [0.49.0] - 2026-11-10

### Fixed
- **视频详情不再阻塞接收线程**：`_on_raw_message`（receiver 线程）移除同步 `_enrich_video`，改为 `listener.consume_messages`（async 消费循环）里 `gateway.enrich_video(msg)`（`asyncio.to_thread`，内部校验 `video_detail_enabled` 与 VIDEO_CARD）。接收线程立即入队不阻塞；单条视频补详情最多 ~8s 延迟，不影响后续帧/心跳/断线检测。

## [0.48.0] - 2026-11-10

### Fixed
- **头像回退 logo + 每次重拉**：`profile` 端点落盘缓存 `data/dyf/profile_cache.json`（含 ts，TTL 300s），重载后（内存清空）读文件直接返回，不再每次重新拉取；前端 Sidebar 头像 `@load` 写 localStorage、`@error` 回退本地缓存的头像（仅一次防循环）——URL 失效/防盗链不再立刻变 logo。

## [0.47.0] - 2026-11-10

### Fixed
- **接收端心跳保活**：`receiver` 补应用层心跳（douyin-im ws-client 协议），`_on_open` 后每 15s `ws.send('hi')` 文本帧，`_on_close`/`_on_error`/`stop` 停止，重连后 `_on_open` 自动重启——修复服务器 ~30s 无心跳断开、1s 重连又断的死循环。
- **路由目标群号为空**：前端连接路由→目标时校验 UMO 会话 id，为空则告警「目标未填写群号/OpenID」且不连接；`scheduleLiveSave` 落盘前清空会话为空的 target（形如 `adapter:GroupMessage:`），避免发送必失败。

## [0.46.0] - 2026-11-10

### Fixed
- **配置回滚（路由重置）**：`config_set` 改 `cfg=dict(config)` 副本后补 `self._config_obj.update(updates)` 同步写本体（AstrBotConfig 是 dict 子类），再 `save_config()`——重载后读回正确配置，路由表不再回滚。
- **好友列表每次重拉**：`gw._friends` 落盘 `data/dyf/friends_cache.json`（含时间戳），重载后（内存清空）读文件缓存，<TTL(300s) 直接返回；超 TTL 或 `?refresh=1` 才重新全量拉取。

## [0.45.0] - 2026-11-10

### Added
- **平台实例级联选择（多机器人）**：后端新增 `platforms` 端点（`platform_manager.get_insts()` → `[{id,type,name}]`）；`groups` 支持 `?platform_id=` 按实例拉取群列表（实例级 `get_group_list`/helper 多来源防御，未指定回退统一 `context.get_group_list()`）。前端目标卡平台下拉改用平台实例列表（value=实例 id 作 UMO 前缀，显示 `name(type)`），选中实例级联加载该实例群列表；`groupsPlatform` 跟踪群列表所属实例防串台；新增目标默认取第一个实例 id；启动加载 `platforms`。多实例部署可精准区分「平台 → 会话」发送。

## [0.44.0] - 2026-11-10

### Fixed
- **浮窗胶囊可拖动**：`.fl-ball` 悬浮球加 `@mousedown` 拖动（`cursor:grab`、`touch-action:none`），拖动后抑制 click 防误展开（`suppressClick`）。
- **清空日志即时反馈**：清屏改为乐观清空（立即置空）+ 请求序号 `pullSeq` 使进行中的轮询结果过期，避免旧数据回填；POST 完成后重新拉取与后端同步。

### Removed
- **浮窗「× 关闭」按钮**：移除 `close()`（含 `saveConfig({float_log_enabled:false})`），关闭全局浮动调试日志只保留设置页开关；浮窗仅保留 折叠（–）/清屏（清）。

## [0.43.0] - 2026-11-10

### Added
- **视频详情 L2 增强**：新增 `video.fetch_aweme_detail`（`GET /aweme/v1/web/aweme/detail/`，a_bogus 签名），视频卡转发前补拉 `desc`（视频文案）+ 详情封面，转发内容变 `标题 + desc + 链接 + 封面图`（卡内无 desc）。开关 `video_detail_enabled`（默认开，关闭则仅 标题+链接+卡内封面）；失败/无 Cookie 优雅回退原内容。

## [0.42.0] - 2026-11-10

### Added
- **视频卡转发带封面图**：`converter` 视频卡分支提取封面（`content.cover_url.url_list[0]` 或 `content.coverUrl` 直链）加入 `media_urls`；`message_builder` 的 `VIDEO_CARD` 媒体 URL 也走 `Image.fromURL`（原先仅 `IMAGE`），转发不再是「标题+链接」无封面。

## [0.41.0] - 2026-11-10

### Fixed
- **看门狗静默误报**：`DouyinReceiver` 新增 `on_frame` 回调，`_handle_frame` 入口对任意帧（含心跳/控制帧）触发，gateway `_on_any_frame` 刷新 `_last_frame_ts`；`_start_receiver` 起始即初始化时间戳。无私信（私信机器人）不再误报「连接僵死」。
- **重试队列永久卡死**：`retry_failed` 捕获 `(TypeError, ValueError, KeyError)`，`failed_sends.json` 单条坏数据（如非法 type 抛 ValueError）不再中断整批重试，重试队列不卡死。
- **限流发送者窗口无上限**：`RateLimiter` 新增 `prune()`，`allow()` 懒触发（>100 窗口且距上次清理 >60s）回收 60s 无活跃的发送者窗口，防长期内存增长。

## [0.40.0] - 2026-11-10

### Fixed
- FloatLog 关闭按钮现在调用 `saveConfig({ float_log_enabled: false })`，刷新后不再重新弹出，且 SettingsTab checkbox 与配置保持一致。
- TopologyFlow 新增路由名改用时间戳+序号唯一后缀，删除中间路由后再添加不再与现有 name 冲突（`_route_diff` 按 name 匹配不再误判）。

## [0.39.0] - 2026-11-10

### Added
- `config_set` 对 `routes` 做结构化 diff（`_route_diff`，按路由 name 匹配）：新增 `+ 路由 "r" → target`、删除 `- 路由 "r"`、目标变更 `~ 路由 "r" 目标: old → new`、来源连接 `~ 路由 "r" 来源 +uid`/`-uid`、类型 `~ 路由 "r" 类型 +t`/`-t`；`pos` 忽略不产生日志。路由表创建/连接/断连/目标/类型操作（全部经 `config/set`）现可在浮窗监控。

## [0.38.0] - 2026-11-10

### Added
- `gateway._on_status` 连接健康日志（进 LogRing）：重连 `[dyf] 连接重连中`、断开 `[dyf] 连接断开`（warning）、错误 `[dyf] 连接错误`（warning）、失效判定 `[dyf] 连接失效判定`（warning）。浮窗可监控连接健康。

## [0.37.0] - 2026-11-10

### Added
- 全局浮窗日志新增两条活动日志（均进 LogRing，浮窗可见）：`config_set` 记录 `[dyf] 配置已更新: [key列表]`（值省略防刷屏）；`RouteResolver.resolve` 改为返回 `(路由名, target)`，转发命中时记录 `[dyf] 命中路由 {name} -> {target}`。浮窗现在可看到消息流转、命中、配置修改、登录态、告警，无需新增接口。

## [0.36.0] - 2026-11-10

### Added
- 高级设置新增「全局浮动调试日志」开关（`float_log_enabled`）：右下角半透明悬浮球，点击展开 320×260 深色日志面板；面板可拖动（位置 localStorage 记住）、可折叠、可关闭；复用 `apiGet('logs')` 数据源，展开时每 3s 轮询、折叠即停；自动滚动到底、清屏按钮、错误/警告行标红；`position:fixed; z-index:40`（高于画布、低于登录弹窗 50）。

## [0.35.0] - 2026-11-10

### Fixed
- 时间戳丢失（发石者记录时间 = 转发时刻、header 时间不对）：`vendored/receiver.py::_handle_frame` 漏取 MessageBody 字段 10 `create_time`，已补入 raw；`message_builder._header` 改用 `msg.timestamp`（消息原始私信时刻）而非 `datetime.now()`。`converter._timestamp_of` 兜底保留作防御。

## [0.34.0] - 2026-11-10

### Fixed
- 好友缓存不过期：`dashboard.friends()` 加 300s TTL（`gateway._friends_ts`），过期自动重拉；`?refresh=1` 强制刷新（来源卡下拉旁新增 ↻ 刷新按钮）。
- 来源卡换 uid 位置跳变：来源节点 id 改用来源对象稳定 `id`（不再含 uid），改来源后位置保留（含未拖过时不再落回默认列）；旧数据无 id 自动迁移。

## [0.33.0] - 2026-11-10

### Fixed
- 来源→路由连接线不即时出现（延迟到下次拖拽才重绘）：内容 watch 漏掉 `match.senders_include`，连接/断开后不触发重建；已补回 `senders_include` 到内容 watch，并在 `onConnect`/`onEdgesDelete` 后直接 `buildEdges()` 立即重绘。

## [0.32.0] - 2026-11-10

### Fixed
- 连接桩抖动导致来源连不上路由：移除 `hover { transform:scale(1.15) }` 与 `-8px` 外移偏移（缩放引起边界变化→鼠标离开→缩小→循环抖动，拖拽连接无法稳定启动）；连接桩加 title 提示连接方向（来源右桩→路由左桩→目标左桩）。

## [0.31.0] - 2026-11-10

### Changed
- 画布移除「来源 / 路由 / 目标群」列标签（卡片自身已标识类型，连线表达关系）。
- 连接桩 Handle 加大（16px + 白边 + z-index 40 + crosshair），连接更易命中；未选来源即拖连路由时提示「请先在来源卡选择来源」。

## [0.30.0] - 2026-11-10

### Added
- 目标卡群聊模式下群号改为下拉选择真实群列表：新端点 `douyin_dm_mover/groups` 调用 AstrBot 适配器统一 `context.get_group_list()`，归一化 `{group_id, group_name}`；下拉 value=群号、label=群名（群号）。无群列表（版本/平台不支持）优雅降级为手动输入，附刷新按钮。

## [0.29.0] - 2026-11-10

### Changed
- 目标卡（默认模式）改为：平台下拉（OneBot / 官方机器人）+ 目标类型下拉（群聊 / 私聊）+ 目标 ID/号码输入（群号 / OpenID）。官方机器人时「私聊」置灰不可选（UI 层切断错误逻辑，切平台时自动回退群聊）。
- 高级目标卡适配器下拉同步改为 OneBot / 官方机器人。

## [0.28.0] - 2026-11-10

### Removed
- 黑白名单机制整体移除：全局 `senders_whitelist`/`senders_blacklist` 过滤（`SenderFilterRule`）、配置 schema 项、路由 `senders_exclude`、前端策略/监控/总览的 +白/+黑 与名单字段。

### Changed
- 路由页改为手动连接（Cloudflare 绑定风格）：从连接桩拖到另一连接桩建立连接（来源→路由→目标），选中连线按 Delete 断开；不再自动连线。
  - 来源→路由连接 = 该来源 uid 加入路由 `match.senders_include`（仅这些来源转发）；路由→目标连接 = 设 `target`。
- 卡片位置持久化：拖拽节点触发实时保存（存 `pos`），刷新后布局保持。
- 目标列分模式：默认仅 QQ群/私聊（`simple_targets`）；「设置 → 高级 → 目标群卡片（高级）」启用后改用适配器+群号高级卡片（`custom_targets`）。
- 路由卡精简：去掉目标下拉与发送者包含/排除输入，仅名称/类型/上移/下移/删除。

## [0.27.0] - 2026-11-10

### Changed
- 来源卡移除「+白/+黑」黑白名单快捷按钮（保留下拉选择来源 + 昵称 + 删除）。

### Fixed
- 侧栏账户头像：已登录但无档案缓存时 `/profile` 主动拉取一次并缓存（此前登录时刻未拉到则一直空，回退显示 logo）；头像加载失败回退 logo。

## [0.26.0] - 2026-11-10

### Changed
- 目标群改为独立实体（`custom_targets`）：+ 添加目标 生成独立目标卡（适配器/群号可编辑、可删除），不再等价于添加路由；路由卡目标改为下拉选择已有目标，删除目标会清空引用它的路由目标。
- 来源卡优雅化：卡片内下拉选择来源（optgroup「最近发石者 / 抖音好友」，好友懒加载），选中后显示昵称+uid 并支持 +白/+黑，可删除；来源列不再直接平铺动态来源。

## [0.25.0] - 2026-11-10

### Changed
- 路由页三个添加按钮改为直接生成对应列卡片（与「+ 添加路由」一致）：+ 添加来源 生成可编辑来源卡（昵称/uid 失焦提交，可移除），+ 添加目标 生成可编辑目标卡（适配器/群号）。移除内联表单。

## [0.24.0] - 2026-11-10

### Added
- 路由页拓扑工具条统一为三个添加按钮：来源 / 路由 / 目标（内联表单：来源填昵称+uid、目标选适配器+群号）。
- 自定义来源（`custom_sources`）持久化，刷新后仍显示；来源卡片可一键移除。
- 实时保存：路由/来源改动防抖 1.2s 静默落盘（`config/set` 新增 `no_reload` 跳过自动重载），状态栏显示「已保存 HH:MM:SS」。

## [0.23.0] - 2026-11-10

### Changed
- 路由页拓扑改用 Vue Flow（@vue-flow/core 1.48.2）：Cloudflare Workers 风格绑定视图——来源/路由/目标群为带连接桩（Handle）的节点，贝塞尔曲线连线（含动画、命中/排除着色、箭头），节点可拖拽布局，画布可缩放平移。
- 纯 DOM 拓扑渲染（topo-svg/topoPos/drawEdgesDom）移除；路由/目标卡片编辑保留（群号失焦提交避免重建丢焦点）。

## [0.22.0] - 2026-11-10

### Added
- 路由页来源列支持切换「最近发石者 / 抖音好友」（familiar-list 全量）：好友卡片显示昵称+备注+头像，点「+白/+黑」加入名单，连线按 uid 匹配路由发送者包含/排除。

## [0.21.0] - 2026-11-10

### Changed
- 响应式（手机/电脑识别）：`useMediaQuery`/`store.isMobile` 监听 `(max-width:768px)`；手机端隐藏侧栏、启用底部导航 `MobileNav`，主区全宽。
- 排布交给 CSS `@media`：手机端 `grid2`/`stats`/`label.f` 单列、拓扑三列→单列、弹窗近全屏（`100dvh`+滚动）、二维码 `min(210px,62vw)` 不再撑爆、日志 `50vh`、`safe-area-inset-bottom`。
- `vite.config` `base:'./'` 校验：产物引用相对 `./assets/`，可嵌入任意路径的 AstrBot WebUI。

## [0.20.0] - 2026-11-10

### Added
- 账户档案：`alemonjs_py/profile.py::fetch_desktop_self_profile`（GET `/aweme/v1/web/user/profile/self/`，昵称/头像），登录 confirmed 后自动拉取一次存登录态；Web 侧栏已登录时显示昵称+头像。
- 好友列表：`alemonjs_py/contact.py::fetch_friend_list`（familiar-list 全量分页，`version_code=21.6.0`，count≤100 循环 cursor，过滤 `user_canceled=0`/空 uid），`alemonjs_py` 导出。
- 后端 API：`douyin_dm_mover/profile`（GET）、`douyin_dm_mover/friends`（GET，未登录返回空，已登录用会话 Cookie+桌面设备拉取）。
- 桌面 REST 通用指纹 `desktop_rest_base_query`（device_platform=win32、screen 1707x1067、UA 去 Mozilla/ 作 browser_version、did/iid/awemeim_guid、channel=0，无 a_bogus）。

## [0.19.0] - 2026-11-10

### Changed
- 前端重构为 Vue 3 + Vite 单页应用：`web/` 源码目录（`App.vue` + `Sidebar`/`LoginModal`/`ConfigField` 组件 + 6 个 Tab 组件），按职责拆分组件（二维码、拓扑图、侧边栏、配置表单等）。
- 构建产物输出到 `views/status/`（`index.html` + 哈希化 `assets/index-*.js/css/logo`，约 96KB JS / 37KB gzip），AstrBot 页面服务直接服务，加载速度更快。
- 拓扑编辑保持纯 DOM（SVG 连线层 + 三列 HTML 卡片），Vue 响应式驱动，目标群/结构变化自动重连。
- 配置字段统一为 `ConfigField.vue`（select/bool/int/umo/senderlist/json 类型），设置/策略分组渲染。

## [0.18.2] - 2026-11-10

### Fixed
- 修复自适应布局失效：`main` 移除 `max-width:1000px` 并加 `min-width:0`（flex 项不撑破容器）；`.app` 加 `width:100%`；`.topo` 加 `width:100%; box-sizing:border-box`；`.td-cols` 改 `1fr 1.4fr 1fr`（各列 `min-width:0`）自适应 iframe 宽度；`.topo-svg` 不再强制 CSS 宽高（随内容 scrollWidth/scrollHeight 扩展），画布/节点随之拉伸。

## [0.18.1] - 2026-11-10

### Fixed
- 路由拓扑画布遮罩问题：弃用 X6（`shape:'html'` 节点渲染遮罩/不可靠），改为纯 DOM 实现——SVG 连线层 + 三列真实 HTML 卡片（来源只读、路由/目标可编辑），卡片为真实表单，无任何遮罩层。
- 移除 X6 外部脚本引用与 484KB `x6.js` 本地资源，减少加载体积。

## [0.18.0] - 2026-11-10

### Changed
- 左上角 logo 换成仓库 logo.png（`assets/logo.png`，256×256 圆角展示）。
- 路由页实现真正的图上卡片编辑：拓扑中的路由节点改为 X6 HTML 节点（真实表单卡片），直接在画布上编辑名称/目标适配器+群号/类型多选/发送者包含排除/上移/下移/删除；目标群卡片同样可编辑（修改后同步到所有指向该群的路由）；移除独立编辑弹窗。
- 卡片输入时只刷新连线（不重建节点，保持输入焦点）；仅目标群变化/结构变化才整图重建。

## [0.17.0] - 2026-11-10

### Changed
- 路由页去掉独立「路由项」编辑列表：编辑功能并入拓扑画布——点击/双击路由节点弹出编辑弹窗（名称/目标适配器+群号/类型多选/发送者包含排除/上移/下移/删除），画布改为大尺寸（min-height 440px）并占满卡片，布局更紧凑、画布更宽敞。
- 路由编辑态改为 JS 数组 `_routes`，节点点击直接编辑，编辑实时预览拓扑。

## [0.16.1] - 2026-11-10

### Fixed
- **更新插件后登录态显示「未知」**：启动加载已保存会话后乐观置为已登录（连接实际失败才降级 EXPIRED），不再长期停留 UNKNOWN；并新增旧 `data/dyf` → `plugin_data/douyin_dm_mover` 登录态迁移，升级插件不再丢 session.json/device.json。
- **路由拓扑图（AntV X6）交互修复**：禁止节点拖动与画布背景平移（只保留 Ctrl/⌘+滚轮缩放）；自动刷新不再重建拓扑图（数据签名判重，保留视口），不再每 5 秒闪回初始态；无路由时中间列显示「暂无路由」虚线占位 + 提示；容器最小高度提高，不再过小。
- **路由页合并单卡**：转发拓扑与编辑路由合并为一张卡片，去掉重复「编辑路由」标题。
- **保存配置自动重载插件**：`config/set` 落盘后自动触发插件重载，免手动点「重载插件」。

## [0.16.0] - 2026-11-09

### Changed
- AntV X6 改为本地打包：`views/status/assets/x6.js`（UMD 484KB，无外部 CDN 依赖），视图用相对路径 `./assets/x6.js` 引用；消除外部 CDN 被 CSP 拦截风险与在线依赖。

## [0.15.0] - 2026-11-09

### Changed
- 路由拓扑图改用 **AntV X6**（纯 JS 图编辑引擎，CDN `@antv/x6@2.18.1`）：平滑阶梯连线、拖拽平移、Ctrl+滚轮缩放、自定义节点样式、点击路由节点定位编辑卡片；X6 加载失败自动回退手写 SVG。

## [0.14.0] - 2026-11-09

### Changed
- 路由页改为「拓扑图 + 编辑」架构图风格：上部 SVG 拓扑图展示转发链路（抖音来源 → 路由 → 目标群 三层节点 + 曲线连线，连线按发送者包含/排除命中高亮/虚线），点击路由节点定位对应编辑卡片；下部保留路由编辑卡片（增删改/↑↓ 排序），编辑实时预览拓扑。

## [0.13.1] - 2026-11-09

### Fixed
- **更新插件掉登录**：登录会话/设备持久化目录改锚定到 AstrBot 数据目录 `data/plugin_data/douyin_dm_mover`（`get_astrbot_data_path()`，取不到回退绝对化 `data/dyf`），不再相对 CWD 落到插件目录内，插件更新/重装不再覆盖 `session.json`/`device.json`。
- **扫码后设置页登录 Cookie 为空**：登录成功后将 `douyin_cookies`/`self_uid`/`device_id` 写回 AstrBot 配置并 `save_config()` 落盘，配置页可见且配置层有兜底（此前只写 `session.json`，配置层从未回写）。
- `main.py` register 插件版本号 0.6.1 → 0.13.0（与 metadata.yaml 对齐）。

## [0.13.0] - 2026-11-09

### Changed
- 已登录时点击左下角卡片弹窗切换为「账号信息」视图（显示 uid / 已连接，隐藏刷新二维码），不再误入扫码页；未登录时才显示扫码登录。
- 配置页增强：设置/策略按语义分组卡片（登录/转发/限流/去重/重试/过滤/告警与适配），每字段显示 schema hint 说明文字，告别单薄配置表。
- 路由表改为卡片式编辑器：每条路由一张卡片（名称 + 目标两段式适配器下拉/群号 + 类型多选 chips + 发送者包含/排除），支持 ↑↓ 排序与删除，替代简陋单表格。

## [0.12.1] - 2026-11-09

### Fixed
- 登录弹窗二维码白底溢出弹窗边界（盒子模型失控）：img 原尺寸渲染未受 `.qr` 包裹类约束，改为 `#mQr` 作用域固定 210×210 + `object-fit:contain` + `overflow:hidden`，右侧按钮不再被挤压，弹窗圆角与视觉平衡恢复。

## [0.12.0] - 2026-11-09

### Changed
- 移除顶部「扫码登录」按钮：登录入口统一到左下角用户卡片弹窗，消除重复入口。
- 登录态展示改为三态明确文案：未登录 / 已登录（uid）/ 登录失效，不再只显示「未知」。
- 设置/策略配置项改为下拉选择，免手填：登录后端、网关模式、MFA 模式、QQ 适配器（enum 下拉 + 中文 label）。
- 默认目标群 / 告警目标改为两段式（适配器下拉 + 群号输入），自动拼接 `adapter:GroupMessage:group`，不再手填完整 UMO。
- 发送者白/黑名单改为 chips 名单（可增删），并支持在监控页/总览点击发石者「+白/+黑」一键加入名单，免手填 uid。
- 保留 AstrBot 深浅主题跟随风格与侧栏布局。

## [0.11.0] - 2026-11-09

### Changed
- 登录入口融合到侧栏左下角：底部用户卡片默认显示「未登录」（带状态指示点），加 hover 效果与 cursor-pointer，点击弹出居中登录弹窗。
- 新增居中登录弹窗（Modal）：半透明模糊遮罩（rgba 黑 60% + backdrop-blur）、深色弹窗本体、右上角关闭 X；内容含标题、左侧二维码占位图、右侧「刷新二维码」按钮、下方「短信验证码」输入框 +「提交」按钮；点击遮罩或 X 关闭（useState 等价显隐控制）。
- 移除侧栏「登录」Tab（登录入口统一到左下角卡片与弹窗，顶部「扫码登录」按钮同样打开弹窗）。
- 设置 / 策略 / 路由页配置项改为中文标签展示（英文 key 经 LABELS 映射），路由表表头改为中文（名称/目标/类型/发送者包含/发送者排除）。
- 保持原 AstrBot 深浅主题跟随风格，未强制暗黑。

## [0.10.0] - 2026-11-09

### Changed
- 配置页重构为侧边栏布局（参考原型骨架，不套用硬编码）：左侧栏 7 个 Tab（总览/登录/路由/策略/监控/日志/设置）+ 主区内容区；所有数据接真实 API，移除硬编码 uid/指标/路由行。
- 总览：状态胶囊 + 4 指标卡（发石者/搬运/路由/去重）+ 最近两列；侧栏底部连接状态卡。
- 登录：二维码 + 喂码 + 刷新/登出/重载独立 Tab。
- 路由：路由表编辑器独立 Tab；策略：限流/去重/过滤/告警表单；设置：登录/转发/来源表单；监控：发石者/记录明细；日志：运行日志。
- 保留 AstrBot 深浅主题 CSS 变量（未引入 Tailwind CDN）。

## [0.9.1] - 2026-11-09

### Changed
- 配置页移除「安装登录依赖」按钮与连接状态「登录后端」行（纯 Python 后端已内置无需安装；后端选择由配置表单 `login_backend` 管理，避免误导）。

## [0.9.0] - 2026-11-09

### Added
- Web 配置页重写：新增 `config/get` + `config/set` 后端端点（读当前配置 + schema、写回 AstrBotConfig 并提示重载生效）。
- 配置表单（33 项分组：登录/转发/限流/去重/重试/过滤/告警）+ **路由表编辑器**（增删改路由项：name/target/types/senders_include/senders_exclude），改配置后点「重载插件」生效。
- 体验优化：登录成功后二维码区显示「已登录」；自动刷新间隔可调（`autoSec`）；发石者/记录项悬停显示原始 detail。

## [0.8.3] - 2026-11-09

### Fixed
- `qr.py` 安全验证判定：`verify_way` 为 `None` 时 `"verify" in None` 抛 `TypeError` 导致登录循环崩溃，改 `(last.get("verify_way") or "")`。
- 发石者时间戳取错字段：`index_in_conversation` 是会话内序号非时间，导致前端 `Invalid Date`/1970；改取 `msg_time`/`create_time` 并统一秒级（毫秒自动换算）。

### Changed
- 发石者列表：类型映射中文（文本/视频卡片/图片/表情/语音/其他），昵称为空回退「用户 `<uid>`」。

## [0.8.2] - 2026-11-09

### Fixed
- `desktop_lite_passport_form_post` 多取一层 `.data`：原版 `requestJson().data`=完整 body，端口返回 `res.get("data")` 丢了顶层 `message`，导致 `send_code` 判不到 `message=="success"`、报"发送短信验证码失败: None"。改返回完整 body，`send_code`/`validate_code` 的 `message`/`data.ticket` 判定恢复。

### Added
- Web 配置页新增「提交验证码」输入框（`POST /douyin_dm_mover/mfa`），可直接喂码给登录 MFA 流程，无需依赖 QQ 群 `/dyf mfa` 指令。

## [0.8.1] - 2026-11-09

### Fixed
- 纯 Python 登录缺少桌面设备注册：此前 `DouyinHttpPy` 默认 `device_id="0"`，`check_qrconnect` 带 0 被抖音反爬限频（`error_code=7`）读不到 `verify_ways`，短信 MFA 永不触发。现移植 `setupDesktopDevice` 回退路径（`device.py`：`guidDeviceId` 十进制 GUID 哈希 + `device.json` 持久化 + saved 复用，与官方非 Windows 行为一致），登录前保证非零 `device_id`。
- `guidDeviceId` 逐字节匹配 Node 参照（`3632482784`）。

## [0.8.0] - 2026-11-09

### Added
- Web 配置页新增「重载插件」按钮（`POST /douyin_dm_mover/reload`）：后台调用 AstrBot `StarManager.reload`，终止当前插件并重新加载，深层代码（`dyf_gateway` 等）无需重启 AstrBot 进程即可生效。

### Fixed
- 重载失效根因：AstrBot 只清 `data.plugins.<dir>.*` 前缀，`main.py` 原清理用 `basename` 前缀——都匹配不到裸名包 `dyf_gateway`/`dyf_core`/`dyf_config`，导致深层模块缓存残留、重载后仍跑旧代码。现改为清裸名包前缀 + 含插件名的模块键。

## [0.7.1] - 2026-11-09

### Fixed
- 自动登录自锁：`login()` 删除 `_login_task` 自检（误判自己刚创建的 task 为"已有登录进行中"），仅保留 `threading.Lock` 并发守卫。
- `get_qrcode` / `check_qrconnect` 响应多取一层 `data`（原版 `requestJson().data`=完整 body，扁平 data 就在 `res["data"]`），修后正常取到 `token`/`qrcode` 与扫码状态。
- `on_status` 未 await（`status()` 与 `_up_sms_mfa_flow` 三处），状态日志不再静默、消除 coroutine 未 await 警告。

## [0.7.0] - 2026-11-09

### Added
- 登录后端迁移为纯 Python：移植 `@alemonjs/douyin` 登录核心（desktop 扫码 + 2046 MFA）到 `dyf_gateway/douyin/login/alemonjs_py/`，含自实现 SM3、jumpbyte `a_bogus`、Passport 签名/表单、CookieJar、HTTP 客户端与扫码轮询编排；登录不再依赖 Node 运行时。
- 新增 `AlemonsPyLogin`（`alemonjs_py_login.py`）作为默认登录后端；Node 桥接保留为可选回退（`login_backend=alemonjs_node`）。
- 「安装登录依赖」入口现提示纯 Python 后端无需安装。

### Verified
- `a_bogus`、`check_qrconnect` URL、desktop-lite MFA URL 逐字节匹配 Node 参照（固定 `nowMs`/`random`）；`buildPassportSignQs` sign/qs 逐字节一致。

## [0.6.1] - 2026-11-09

### Changed
- 登录不再自动安装依赖：点击「登录 / 刷新二维码」仅检测 `@alemonjs/douyin`，未安装时提示「请先到 Web 配置页点击『安装登录依赖』，或手动执行 npm install @alemonjs/douyin」；配置页「安装登录依赖」按钮为唯一安装入口（仍可一键安装）。

## [0.6.0] - 2026-11-09

### Added
- 登录依赖自动安装：插件内置 `package.json`/`package-lock.json`（锁定 `@alemonjs/douyin@2.1.1`），扫码登录前自动检测并 `npm install`（缺装时），零用户操作。
- Web 配置页「安装登录依赖」按钮：`POST /douyin_dm_mover/install-alemonjs` 一键安装/重装；`status` 接口返回 `alemonjs_installed`，视图显示「已安装 / 缺依赖」徽标。
- 登录后端与依赖安装说明写入 README（Node >= 20.19、自动安装、回退 `douyin_spider`）。

## [0.5.0] - 2026-11-09

### Changed
- 登录后端重构：默认改用 `@alemonjs/douyin`（Node 桥接）作为唯一扫码登录后端，其 `getQrcode`/`checkQrconnect`/`sendQrMfaCode`/`validateQrMfaCode` 完整接管扫码 → 2046 短信二次验证 → 会话；内置 `DouYin_Spider` 登录仅作 `login_backend=douyin_spider` 回退。
- 登录实现改为异步 Node 子进程桥接（`alemonjs_bridge.mjs` + `login/alemonjs.py`，NDJSON 行协议），二维码以 SDK 返回的 PNG base64 直接渲染，MFA 沿用 `/dyf mfa <验证码>` 喂码。
- 会话持久化支持 alemons 后端：无 `ticket`/`private_key`（由 cookie 直连建 WS）时 `SessionStore.has_valid()` 放宽。
- 新增配置项 `login_backend`（默认 `alemonjs`）；二维码接口兼容 `data:image` data URL。
- 安装说明补充 Node.js >= 20.19 与 `npm install @alemonjs/douyin`。

## [0.4.1] - 2026-11-08

### Fixed
- 登录按钮冲突：合并「刷新登录二维码 / 登录」为单按钮「登录 / 刷新二维码」，两者此前都触发 `gateway.login()`，第二个因锁返回「已有登录进行中」。
- 登出无状态判断：无有效会话时 `gateway.logout()` 返回 `False`，接口返回「当前未登录，无需登出」，不再无条件报「已登出」；`inprocess`/`subprocess` 两实现同步。
- 登录状态可见性：`status` 接口新增 `login_in_progress`，视图登录态旁显示「登录进行中」徽标。

## [0.4.0] - 2026-11-08

### Added
- 无会话自动扫码登录：插件启动时若无有效会话且未配置 `douyin_cookies`，自动发起扫码登录并生成二维码，无需手动点击「刷新登录二维码」。
- 登录流程日志：扫码启动 / 二维码已生成 / 登录成功失败 各阶段写入运行日志，便于在视图「运行日志」页观察登录进展。

### Fixed
- 2046 二次验证可见性：`auto_sms` 模式发送短信验证码后明确提示「请用 `/dyf mfa <验证码>` 喂码」，此前静默发码并等待喂码，用户不知情导致登录看似卡住。

## [0.3.2] - 2026-11-08

### Fixed
- 唯一名化 `core`/`gateway` 包（→ `dyf_core`/`dyf_gateway`）：`main.py` 的 `from core.dashboard import` 此前可能解析到其它插件同名 `core` 包或残留缓存，导致加载旧签名 `DashboardApi`（`takes 4 positional arguments but 5 were given`）；唯一命名空间彻底隔离，`worker` 启动模块名同步更新。
- `DashboardApi` 业务参数现为 `['context','gateway','forward_manager','logring']`，与 `main.py` 调用匹配。

## [0.3.1] - 2026-11-08

### Changed
- 插件入口自清洁：`main.py` 顶部强制插件目录置 `sys.path` 最前，并清理本插件前缀残留模块缓存，确保 AstrBot 重载时加载新代码而非旧缓存。
- 模块唯一命名：`config.py` 重命名为 `dyf_config.py`，避免与其它插件顶层裸名冲突。
- `DouyinForwardPlugin.__init__` 增加 `_purge_own_modules()`，仅清理 `douyin_dm_mover.` 前缀子模块，不动裸名模块以免误伤其它插件。

## [0.3.0] - 2026-11-08

### Added
- WebUI 视图新增「运行日志」页：展示最近 200 条 `[dyf]` 日志（时间/级别/内容，最新在前），按级别着色，支持刷新/清空，纳入自动刷新；经 `core/logs.py` LogRing 环形缓冲 + loguru sink 捕获插件自身日志。
- 插件 Web API 新增 `logs`(GET) 与 `logs/clear`(POST)，供日志页调用。

### Fixed
- `DouyinForwardPlugin.__init__` 的 `config` 参数可缺省：AstrBot 某些加载路径仅传 `context` 实例化时不再因缺少 `config` 崩溃。

## [0.2.1] - 2026-11-08

### Fixed
- WebUI 视图接口 404：bridge 调用 endpoint 不再含插件名前缀，Python 侧路由注册保留前缀。
- `status` 与 `/dyf status` 对非 dict `sources` 配置的防护（原 `AttributeError` 导致 WebUI 接口 500）。
- 扫码登录 `ModuleNotFoundError: utils.bd_ticket`：补齐 vendored 登录 utils 依赖闭包（12 个模块 + 资源 + `acrawler_runtime/`），登录二维码恢复生成。

## [0.2.0] - 2026-11-08

### Added
- 扫码登录健壮化：复用 DouYin_Spider `login_api.py`（vendored/login 逐字节拷贝，保留 P-256 密钥对与 Cookie 域过滤），不重写原逻辑。
- 2046 风控二次验证独立支路：注入 `check_qrcode`/`_raise_if_blocked` 拦截 error_code=2046，按 token 去重；`mfa_mode` 支持 `auto_sms`/`manual_command`/`alert_wait` 三种模式。
- 会话持久化：登录会话落盘到 `data/dyf/session.json`（cookie/ticket/private_key/device_id 等），登录与私信接收共享同一份 cookie；启动时会话优先。
- 登录管理命令：`/dyf login`、`/dyf logout`、`/dyf mfa [验证码]`；二维码推送到 `alert_target`，MFA 由管理指令喂码。
- WebUI 可视化视图 `views/status/index.html`：展示连接状态、最近发石者、最近搬运记录、登录二维码；支持「刷新登录二维码 / 登录 / 登出 / 清空记录」与自动刷新。
- 插件 Web API：经 `context.register_web_api` 注册 `status`/`senders`/`records`/`qrcode`/`qrcode/refresh`/`login`/`logout`/`records/clear`，供视图通过 bridge SDK 调用。
- 登录二维码渲染为 PNG（`qrcode` + `Pillow` 依赖），此前误用 `Image.fromURL` 抓登录页必然失败。
- `display_name`（"搬搬抖音的石"）。

### Changed
- 版本号 `0.1.0` → `0.2.0`（metadata.yaml 与 `@register` 同步）。

### Fixed
- 插件在 AstrBot 包式导入（`data.plugins.<dir>.main`）下无法加载：`main.py` 导入前自举插件根目录到 `sys.path`，修复 `No module named 'config'`（顶层绝对导入 `config`/`core`/`gateway` 失败）。
- subprocess 网关竞态：worker 发出 `auth_failure` 后随即退出时，`_watch_process` 可能先于 `_read_stdout` 读到退出码，把鉴权失效误判为普通崩溃；现退出后先排空 stdout 状态行再判定。

## [0.1.0] - 2026-11-08

### Added
- 初始发布：抖音个人号私信（含视频/分享卡片）自动搬进指定 QQ 群。
- 接入层：复用 DouYin_Spider WebSocket 协议（vendored 子集），支持 `inprocess` 线程与 `subprocess` 子进程两种网关模式。
- 转发核心：多来源/多类型路由、去重（缓存窗口）、限流（全局 + 按发送者）、关键词/黑白名单过滤、失败重试缓存。
- 登录态失效主动检测与告警（关闭码 + 关键字 + 看门狗），不静默重连。
- `self_uid` 配置/缓存/自动三级解析；协议变更局部替换边界清晰（vendored 目录）。
- 管理命令：`/dyf status`、`/dyf uid`、`/dyf test`。

[0.2.0]: https://github.com/cyqmq/astrbot_plugin_douyin_dm_mover/releases/tag/v0.2.0
[0.1.0]: https://github.com/cyqmq/astrbot_plugin_douyin_dm_mover/releases/tag/v0.1.0

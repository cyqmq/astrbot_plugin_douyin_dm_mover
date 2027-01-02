# astrbot_plugin_douyin_dm_mover

把抖音账号收到的私信和群消息，按你设定的规则自动搬到 QQ 群或 QQ 私聊。

AstrBot 插件（2.0）：用抖音个人号扫码登录，收到的文本、图片、视频卡片、表情、语音等消息会按「转发规则」匹配，
套上你选好的「消息模板」，再通过 NapCat（`aiocqhttp`）或 QQ 官方机器人（`qq_official`）发出去。
所有设置都在插件页面的「搬运控制台」里点点鼠标完成，改完立即生效，不用重载插件。

## 功能

- **五个页面，一个控制台**：首页 / 转发规则 / 消息模板 / 记录 / 设置；顶栏右侧的「账号与连接」可以查看登录状态、扫码登录、退出登录。
- **转发规则**：规则从上到下依次匹配，一条消息可以命中多条普通规则（都会转发）。每条规则可以指定：
  谁发来的（全部 / 仅私聊 / 仅群聊 / 指定的好友或群）、消息类型、关键词（包含 / 排除）、
  转发到哪些目标、每个目标用哪个模板。可以调整顺序、启停、复制、删除、单独发一条测试消息。
- **兜底规则**：只在普通规则都没命中时才生效，只能有一条，固定排在最后。
- **目标资源**：QQ 群 / QQ 私聊单独管理，可以被多条规则引用、单独发测试消息、设默认模板；草稿目标（还没填完）不能被规则引用。
- **消息模板**：积木式拼装（文字、图片、视频、链接、按钮……），带手机气泡预览和校验；QQ 官方机器人每条消息最多带 1 个图片/视频，选超了会直接拦住并说明原因。
- **记录**：搬运记录（收到、已送达、发送失败、媒体下载失败、跳过等）、运行日志、待处理事项（可以立即重试 / 忽略 / 批量重试）。
- **设置**：限速、去重、失败重试（最多尝试几次 + 每次等多久）、断线补拉（只记录、不转发）、日志详细程度、告警通知会话（可发测试告警）。
- **未登录也能看**：没登录抖音时可以查看已有规则和模板，要新建、修改、启停时会拉起扫码登录。
- **从 1.x 升级**：第一次启动时会把旧版留下的规则、模板和设置自动转换成新格式，并生成转换报告；不覆盖已有数据。

## 安装

在 AstrBot 控制台 → 插件管理 → 从 GitHub 安装，填入仓库地址：

```
https://github.com/cyqmq/astrbot_plugin_douyin_dm_mover
```

或把本仓库 `git clone` 到 AstrBot 的插件目录（如 `data/plugins/`）后重启 AstrBot。

> 需要 AstrBot 版本 `>=4.29.4,<5`。
> 依赖由 `metadata.yaml`（`pip_install`）与 `requirements.txt` 声明并在安装时自动拉取：
> `websocket-client>=1.6.0`、`ecdsa>=0.18.0`。

## 快速开始

1. 安装插件后重载 AstrBot。
2. 在 AstrBot 控制台打开本插件页面的「搬运控制台」。
3. 点右上角状态芯片（或首页的「扫码登录」），用抖音 App 扫码并在手机上确认。
   如果手机要求输入验证码，按界面提示填写（也可以在聊天里用 `/dyf code 验证码`）。
4. 到「转发规则」点「新建规则」：填规则名 → 选谁发来的消息 → 选消息类型 → 添加转发目标（QQ 群 / 私聊）并选模板 → 保存。
5. 在规则卡片上点「发测试消息」，确认 QQ 那边收到后再让它正常跑。

## 命令

聊天里也可以直接用（和界面互不影响）：

| 命令 | 说明 |
|------|------|
| `/dyf status` | 查看登录状态、消息接收状态、待发送 / 发送失败条数和累计数字 |
| `/dyf login` | 开始扫码登录，二维码会发到聊天里 |
| `/dyf code 123456` | 提交手机收到的验证码 |
| `/dyf logout` | 退出登录并清除本机登录信息 |
| `/dyf reconnect` | 重新连接抖音（不用重载插件） |
| `/dyf test 群号` | 向指定 QQ 群（或目标编号）发一条测试消息 |
| `/dyf recover` | 立即补拉一次遗漏的消息（只记录，不转发） |

## 数据放在哪

都在 AstrBot 数据目录的 `data/plugin_data/douyin_dm_mover/` 里，插件更新 / 重装不会丢：

| 文件 | 内容 |
|------|------|
| `rules.json` / `targets.json` / `templates.json` / `settings.json` | 规则、目标资源、消息模板、设置（界面里保存的） |
| `state.db` | 待发送 / 发送失败 / 搬运记录 / 去重等运行数据 |
| `session.json`、`device.json` 等 | 抖音登录态（扫码登录后自动保存） |
| `migration_report.json` | 从旧版转换数据的结果（有转换过才有） |

旧版插件的数据（AstrBot 里的插件配置、`data/dyf/` 下的登录态）会在第一次启动时自动转换；
之后也可以在「设置 → 高级」里点「重新转换」（只补空文件，不覆盖已有数据）。

插件配置页（AstrBot 自带的插件配置）在 2.0 里不需要填写，所有设置都在「搬运控制台」里。

## 界面源码与本地预览

界面源码在 `ui/`（Vue 3 + Vite，无第三方 UI 库），打包产物输出到 `views/status/`，在 AstrBot 控制台的插件详情页里打开。

不启动 AstrBot、不会真的发消息的本地预览：

```bash
cd ui && npm ci && npm run build
python ui/mock/server.py                       # 假数据预览：http://127.0.0.1:8765/
python ui/mock/server.py --port 8766 --empty   # 空数据预览（刚装好、还没登录的样子）
```

页面顶部会有一个可关闭的小提示「本地预览 · 假数据 / 空数据」，和真实界面区分开；预览模式下「发测试消息」等操作只会模拟。
地址后加锚点可直接看某个状态：`#dark`（深色）、`#drawer`（账号与连接）、`#login`（扫码登录）、
`#rules`、`#templates`、`#records`、`#logs`、`#settings`、`#advanced`，多个用逗号隔开。

## 开发与测试

```bash
pip install -r requirements.txt pytest ruff
pytest                              # 使用 tests/ 与 pytest.ini（pythonpath=.）
ruff check .                        # 静态检查（配置见 ruff.toml）
python -m compileall -q douyin_mover main.py
cd ui && npm ci && npm run build    # 界面构建，输出到 views/status
```

- **代码结构**：`main.py` 是 AstrBot 入口（生命周期 + `/dyf` 命令）；业务都在 `douyin_mover/` 包里——
  `core/`（纯领域：模型、规则匹配、模板渲染、校验）、`douyin/`（抖音适配：扫码登录、接收、补拉、媒体详情）、
  `delivery/`（投递：排队、发送、重试、平台适配）、`app/`（装配、接口、迁移、日志）、`migrate.py`（旧数据转换）、`store.py`（SQLite 持久化）。
- **测试桩**：`tests/helpers.py` 在导入时把最小 `astrbot.*` 桩写入 `sys.modules`，并提供 `FakeContext`，使测试不需要真实 AstrBot 环境即可运行。
- **接口契约**：见 [`docs/API-v2.md`](docs/API-v2.md)（界面用到的全部接口与返回结构）。
- **CI**（`.github/workflows/ci.yml`）：`ruff check`、`compileall`、`pytest`，以及 `ui/` 的 `npm ci` + `npm run build`。

## 说明与注意

- **接入方式**：以抖音个人号登录态接收消息（非官方接口），不是抖音官方开放的机器人能力；账号被要求重新登录时，按界面提示重新扫码即可。
- **QQ 官方机器人**：只能发群聊、每条消息最多带 1 个图片/视频（界面上选模板时会直接拦住）；NapCat（`aiocqhttp`）没有这个限制。
- **补拉回来的消息只记录、不转发**：断线重连后补拉的历史消息会记进记录里并写明原因，不会重新发到 QQ，避免刷屏。
- **告警**：登录失效、全部目标都发送失败等情况会发到「设置」里选的告警通知会话；不选就不发。

## 许可

- **插件本体**：MIT License（见 [LICENSE](LICENSE)，Copyright © 2026 contributors）。
- **第三方代码声明**：`douyin_mover/douyin/` 里有一部分移植 / 摘取自其他项目的代码，来源与许可见 [LICENSE](LICENSE) 的例外声明：
  - `alemonjs/` 登录核心移植自 `@alemonjs/douyin`，其中 `bd_ticket.py` 移植自 [cv-cat/DouYin_Spider](https://github.com/cv-cat/DouYin_Spider)（上游未提供开源许可文件，仅限学习与技术研究使用）；
  - `media.py` 中的视频信息规范化摘取自 [z-mio/ParseHub](https://github.com/z-mio/ParseHub)（MIT）；
  - `frontier.py`、`sync.py`、`api.py`、`proto.py` 中的 Desktop Frontier 协议实现移植自 [zhinjs/douyin-im](https://github.com/zhinjs/douyin-im)（MIT）。

## 借鉴与致谢

- **Desktop Frontier 协议实现**：移植自 [zhinjs/douyin-im](https://github.com/zhinjs/douyin-im)（MIT License，
  Copyright (c) 2025-2026 Zhin.js contributors）的 `src/services/im/`——Desktop 身份与 Frontier URL、帧解压、ACK、游标与去重、push 解析等。
- **登录核心**：移植自 `@alemonjs/douyin`（desktop 扫码 + 二次验证）。
- **视频信息规范化**：摘取自 [z-mio/ParseHub](https://github.com/z-mio/ParseHub)（MIT License，Copyright (c) 2024 梓澪）。
- **票据与只读接口**：`bd_ticket.py` 移植自 [cv-cat/DouYin_Spider](https://github.com/cv-cat/DouYin_Spider)（上游未附开源许可，仅限学习与技术研究，请勿用于商业分发；如需商用请先取得上游作者授权）。

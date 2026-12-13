# hermes-hlj

企业微信排障机器人：**Hermes 作为 Router，ZCode / Codex 作为后台 Worker**。
仓库里是 Router 插件、Worker、技能和配置模板；clone 到一台新机器后跑三个脚本即可启动。

> 不是安装包，也不是 Docker 镜像。就是普通的 GitHub 项目：`git clone` → `./install.sh` → `./start.sh`。

## 它做什么

```
企业微信消息
   │  WebSocket 长连接（出站，无需公网端口）
   ▼
Hermes Gateway ── Router（判断 闲聊 / 排障 / 咨询 / 需求）
   │  team_dispatch / team_followup
   ▼
隔离 Worker（ZCode 优先，缺失时回退 Codex）
   ├─ 只读 SLS 日志（经 AgentScope 网关）
   ├─ 只读代码快照检索
   └─ 双通道回报：反馈群摘要 + 研发群完整报告
```

## 环境要求

完整的准备清单（每项的检查命令、怎么装、缺了是什么报错、要能访问哪些地址）见
[docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)。下面是摘要。

| 依赖 | 说明 |
|---|---|
| macOS / Linux | macOS 是主要目标。Linux 上安装脚本和自检已在无 Hermes 的容器里跑通；gateway 与 Worker 在 Linux 上未验证，且 ZCode 没有 Linux 版，只能走 Codex |
| `git`、`curl` | clone 本仓库；机器上没有 Hermes 时，官方安装器也要用 |
| `python3` 3.9+ | 只用来跑本仓库的安装、启动、预检脚本。Hermes 自己的运行时（Python 3.14、Node）由它的安装器负责 |
| Hermes Agent | `install.sh` 检测不到时会调用官方安装脚本，需要能访问 GitHub |
| ZCode（推荐） | 默认 Worker 引擎；从已安装的 `/Applications/ZCode.app` 自动探测 |
| Node 22.13+ | ZCode 命令行用到了 `node:sqlite`，Node 20 起不来（实测 26 可用、20 不行）。安装器会挑第一个能启动 ZCode 的 Node，通常是 Hermes 安装器放在 `~/.hermes/tools` 的那份 |
| Codex CLI（可选） | 没有 ZCode 时的回退引擎，`npm i -g @openai/codex` |
| 代码快照（可选） | 只读目录，用于代码级定位；没有时 Worker 只依据日志 |
| AgentScope 查询密钥 | 排障必需。仓库不带，每台机器导入一次，见[日志查询密钥](#日志查询密钥) |

## 快速开始

```bash
git clone <this-repo> hermes-hlj
cd hermes-hlj

./install.sh                 # 探测本机路径，写入 ~/.hermes
$EDITOR ~/.hermes/.env       # 填中转站、企业微信、webhook 等
./install.sh                 # 再跑一次：用 .env 生成 Worker 引擎配置
python3 plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py import   # 每台机器一次：导入查询密钥
./doctor.sh                  # 预检；加 --network 可探测中转站端口
./start.sh                   # 前台启动 gateway

# 或者安装完成后直接：
./run.sh
```

想装到独立目录（不碰现有的 `~/.hermes`）：

```bash
./install.sh --home /path/to/profile
HERMES_HOME=/path/to/profile ./start.sh
```

目标目录里如果有指向别处的软链接（例如旧版插件的 `plugins/hlj-team`），安装器会在写入任何文件之前停下并提示：
自己移除链接，或改用 `--home`。已经指向本仓库副本的软链接会保留并跳过同步。

## 目录结构

```
.
├── install.sh              # 一次性安装 / 升级
├── start.sh                # 前台启动 gateway
├── stop.sh                 # 按 gateway.pid 停止
├── status.sh               # 查看 gateway 与企业微信连接状态
├── doctor.sh               # 预检
├── bin/hlj-hermes          # 带 .env 的 hermes 命令包装
├── config/config.yaml.tpl  # 配置模板（@...@ 由 install.sh 渲染）
├── plugins/hlj-team/       # Router 插件 + Worker + 任务库
├── skills/                 # hlj-sls-troubleshooting / technical-writing
├── scripts/                # setup_home / launch / doctor / 审计
├── tests/                  # 可移植性测试
└── repos/                  # 代码快照挂载点（默认空）
```

安装后的运行时目录：

```
$HERMES_HOME/
├── config.yaml             # install.sh 渲染
├── .env                    # 密钥，权限 600
├── plugins/hlj-team/       # 每次 install 同步
├── skills/                 # 每次 install 同步
└── hlj-team/
    ├── tasks.sqlite3       # 任务库
    ├── work/               # 每个任务的产物
    ├── codex-home/         # Codex 隔离 home + config.toml
    └── zcode-data/         # ZCode provider 配置（含 key，权限 600）
```

## 关键配置

按部署不同而不同的配置有两处，都不在仓库里：

- `$HERMES_HOME/.env`：密钥和地址。完整列表见 [.env.example](.env.example)。
- `config/private/`：花名名单和企微 ID。仓库只带 `.example.yaml`，安装器把真实文件拼进 `config.yaml`；
  第一次 `./install.sh` 会从示例复制一份，机器人的消息在换成真实值之前不会发到真实的群和人。

| 变量 | 必填 | 说明 |
|---|---|---|
| `HLJ_RELAY_BASE_URL` | 是 | OpenAI 兼容中转站，结尾 `/v1` |
| `GLM_API_KEY` | 是 | Router 与 Worker 共用的主中转站 key |
| `DEEPSEEK_API_KEY` | 否 | 备用线路；不填则关闭自动切换 |
| `WECOM_BOT_ID` / `WECOM_SECRET` | 是 | 企业微信智能机器人 |
| `HLJ_ROUTER_MODEL` | 否 | 默认 `glm-5.3-flash` |
| `HLJ_WORKER_MODEL` | 否 | 默认 `glm-5.3` |
| `HLJ_RELAY_WIRE_API` | 否 | 仅 Codex 使用：`chat` 或 `responses` |
| `HLJ_HPLUS_COOKIE` / `HLJ_HPLUS_TOKEN` | 否 | H+ 客资实时查询 |
| `HLJ_FEEDBACK_WEBHOOK_URL` / `HLJ_DEEP_WEBHOOK_URL` | 否 | 反馈群/研发群群机器人 |
| `HLJ_WORKER_DASHBOARD_PORT` | 否 | 默认 `9120` |
| `HLJ_GITLAB_URL` 等 | 否 | bugfix 自动开合并请求；见下文 |

## 日志查询密钥

AgentScope 网关从 2026-11-24 起校验一把团队共享的查询密钥，仓库里不带它。每台机器导入一次（交互式输入，不进 shell 历史）：

```bash
python3 plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py import
```

密钥落在 `~/.config/hlj-ai-agents/agent-scope-sls-key`（目录 700、文件 600）；也可以改用环境变量 `AGENT_SCOPE_SLS_API_KEY`。
`./doctor.sh` 会检查它。没有密钥时查询一律 `401 SLS_QUERY_UNAUTHORIZED`，任务以 `SLS_QUERY_FAILED` 结束。

## Worker 引擎

安装时自动探测，优先级：

1. `HLJ_ZCODE_BIN` + `HLJ_ZCODE_NODE_BIN`
2. `/Applications/ZCode.app/Contents/Resources/glm/zcode.cjs` + PATH 中的 `node`
3. `HLJ_CODEX_BIN` / PATH 中的 `codex`

ZCode 是当前生产使用的引擎，行为最接近原实现。Codex 是回退项，注意它从 0.158 起只支持
`/v1/responses`；如果你的中转站只有 `chat/completions`，请使用 ZCode。

## 故障自动切换

主中转站故障时，Router 和 Worker 会分别切到 DeepSeek：

| 层 | 行为 | 产物 |
|---|---|---|
| Router | `fallback_providers` 命中 429 / 5xx / 401 / 空流后切到 `deepseek-chat` | Hermes 会话内自动续跑 |
| Worker | 主线路失败后，下一次尝试改走 `https://api.deepseek.com/v1` + `deepseek-chat` | `provider-fallback.json`、`provider-route.json` |

触发切换的是**线路级错误**：502、空流、超时、认证失败、额度不足、模型不可用。
协议错误（缺少技能、输出格式不对、会话不存在）不会切换，避免把真正的任务问题掩盖掉。

配置只需要在 `.env` 里加：

```bash
DEEPSEEK_API_KEY=sk-...
```

验证：

```bash
./doctor.sh                       # 看 worker fallback 是否已生成
./bin/hlj-hermes fallback check   # Router 备用链路静态自检
./bin/hlj-hermes fallback check --live   # 可选：真实发一次最小请求
```

注意两点：

- DeepSeek 的工具调用能力和 GLM 不完全一致，复杂代码检索任务切过去后质量可能下降；
- 切换会重新读取完整上下文，Prompt Cache 失效，成本会上升。

## 结果发出去之前的三道检查

Worker 的结论在发给任何群之前依次过三道关，都在 worker 里完成，Router 不负责判对错：

1. **运行时规则**：两段式输出、长度上限、按任务类型必须有的要素（排障要有根因、证据、影响、建议），不含密钥和"任务未完成"这类占位话。
2. **标识符核对**：报告里引用的订单号、traceId、userId 必须能在本次任务拿到的日志、请求和代码资料里找到，防止编造。
3. **独立复核**：一个没参与分析的新会话，只拿到原始问题、证据和这份结果。默认是宽松模式，只有四种情况才拦：结论与证据矛盾、答非所问、泄密、危险建议；拿不准就放行。它同时可以把给提问者看的那段摘要改通顺，改写稿要重新过一遍前两道检查才会采用，否则用原文。

没通过时把修改要求交回同一个会话修：规则问题最多 2 轮，复核问题最多再修 1 轮。仍然过不了时：

- 规则问题：任务判失败，只发失败通知。
- 复核问题：结果标成"未通过复核"。研发群收到分析和复核意见，反馈群只被告知"已转研发确认，暂不作为结论"。
- 复核自身出错（超时、输出不是约定格式）：不拦结果，按前两道检查的结论发布。

两个开关都在配置模板的 `worker` 下：

| 配置 | 作用 |
|---|---|
| `supervisor_strictness` | `lenient`（默认）如上；`strict` 按全部标准判，包括事实有没有依据、结论与证据是否自洽，并且不改写 |
| `supervisor_max_rounds` | 复核不过时最多再修几轮，默认 1；设为 0 关闭复核 |

改模板里的值，再跑一次 `./install.sh`，`config.yaml` 会随之重新生成。

复核用的是和 Worker 相同的引擎与模型，独立性来自新会话和只读的角色，不是不同的模型。它没有在真实任务上校准过，所以先从宽松开始：上线后看 `verification-attempts.json` 和 `final-result.json` 里的复核记录，放过的问题多了再换成 `strict`。

Worker 结束时会在输出末尾打一行任务回执。Router 认出这是完成通知后，直接把任务库里已校验的摘要原样回复，不再让 Router 的模型重新组织语言。

## 复核置信度低时：MCode 独立重分析

复核员的裁决里带一个 `confidence`（0 到 1）。低于阈值时，Worker 在发布前把这次任务交给 MiniMax MCode
做一次**独立重分析**：新开一个无头会话（`mcode exec`），只给原始请求、日志和代码证据，不给上一轮结论。
MCode 的结果要过同样的运行时规则和标识符核对，才会顶替原结果。

任何一步不成立都保留原结果，不会因为第二意见把任务卡住：

| 情况 | 行为 |
|---|---|
| MCode 结果通过校验 | 采用 MCode 的结果，`final-result.json` 里 `supervisor.escalation.status` 记为 `replaced` |
| MCode 输出不合协议或没过校验 | 保留原结果，记为 `rejected_output` |
| MCode 找不到、超时、退出码非 0，或任务状态不是 `succeeded` | 保留原结果，记为 `failed`，原因写失败代码 |
| 复核被关掉，或裁决里没有 `confidence` | 不介入 |

配置都在 `$HERMES_HOME/.env`：

| 变量 | 默认 | 说明 |
|---|---|---|
| `HLJ_ESCALATION_CONFIDENCE_THRESHOLD` | `0.7` | 低于它才介入；`0` 关闭 |
| `HLJ_MCODE_ESCALATION` | `auto` | `auto` 只在找得到 MCode CLI 时介入；`on` 找不到也尝试；`off` 关闭 |
| `HLJ_MCODE_BIN` | 空 | MCode CLI 路径，留空用 PATH 里的 `mcode` |
| `HLJ_MCODE_DATA_DIR` | 空 | MCode 数据目录（登录态），留空用 `~/.minimax` |
| `HLJ_MCODE_PERMISSION` | `smart` | 传给 `mcode exec --permission`：`smart` / `full` / `off` |
| `HLJ_MCODE_TIMEOUT` | `1800` | 单次重分析超时（秒） |

前提是跑 Hermes 的那台机器上装了 MCode CLI 并登录过（`mcode login`）。MCode 用自己的数据目录保存登录态，
所以它不像 ZCode/Codex 那样跑在隔离的 HOME 里，只继承 PATH、语言和代理设置；它的工作目录仍然是任务沙箱，
提示词要求只读、不写代码仓库。`./doctor.sh` 不检查 MCode，没装时 `auto` 模式只是不介入。

## bugfix 自动开 GitLab 合并请求：只提分支，等人审

排障任务在结论通过独立复核之后，可以让 Worker 直接把修复做成一个合并请求，交给人审。这一步**不碰主干、不自动合并**：

1. 同一个引擎会话再跑一轮，只输出一个补丁（JSON）：每个文件要么是逐字替换片段（`old` / `new`），要么是新建文件的完整内容。
2. 补丁逐个文件与 GitLab 目标分支上**现在的内容**比对：`old` 必须恰好出现一次，对不上、出现多次、文件不存在或已存在，就不开合并请求。
3. 建一个独立分支（默认 `hlj-fix/<任务号>-<随机后缀>`）→ 在该分支上提交一次 → 开合并请求 → 在合并请求上指定审核人。

GitLab 是通过 REST API 访问的，不需要本地 clone，令牌只出现在请求头里。审核人必须是项目成员，写用户名时按用户名或姓名精确匹配，匹配不到就不开——把审核挂到错的人身上等于没人审。

| 配置 | 说明 |
|---|---|
| `HLJ_GITLAB_URL` | 自建 GitLab 网址。留空则整个功能不启用 |
| `HLJ_GITLAB_TOKEN` | 访问令牌（api 权限） |
| `HLJ_GITLAB_PROJECT` | `group/project` 或数字项目 ID |
| `HLJ_GITLAB_REVIEWERS` | 审核人，用户名或数字 ID，逗号分隔；留空不开 |
| `HLJ_GITLAB_TARGET_BRANCH` | 目标分支，默认 `main` |
| `HLJ_GITLAB_BRANCH_PREFIX` | 分支前缀，默认 `hlj-fix/` |
| `HLJ_GITLAB_MR` | `auto`（默认）或 `off` |

边界：

- 只有 **bugfix 任务**、且结论**通过独立复核**才会走这一步；使用咨询、需求分析、被复核打回的结果都不会开。
- 不允许删除或重命名文件，不允许改 `.env`、密钥、证书和 `.git`。
- 模型自己没把握时会输出「跳过」，这时不开合并请求，研发群会看到原因。
- 这一步失败**不会让任务失败**：分析结论照常发布，研发群报告里会写明卡在哪一步、错误码是什么。
- 补丁内容只进 GitLab；任务沙箱里只留一份 `patch-summary.json`（路径和改动处数），`merge-request.json` 记录分支、链接和审核人。

常见的错误码：`GITLAB_NOT_CONFIGURED`（没配网址/令牌/项目）、`GITLAB_REVIEWERS_MISSING`、`GITLAB_REVIEWER_NOT_FOUND`、`GITLAB_UNAUTHORIZED`、`PATCH_EDIT_NOT_FOUND`（补丁与目标分支对不上）、`PATCH_DECLINED`（模型主动放弃）、`REVIEW_NOT_PASSED`。

## Router 会反问

这个机器人面向顾问，所以 Router 只问他们手上有的信息。排障类请求如果还没有可用的线索，`team_dispatch` 不建任务，而是返回一句要问的话：

- 先问**怎么找到这个单子或客户**：订单号（F 开头的履约单号最好），或客户的手机号 / 姓名 / 微信号。
- 再问**大概什么时候发生的**：刚刚 / 今天上午 / 今天下午 / 昨天 / 更早。

一次只问一个，最多问两个。用户说不知道，就照常派单。使用咨询和需求分析不反问。服务名、环境、traceId、日志这些顾问接触不到的东西，不会出现在问题里。

线索的用法决定了这个顺序：订单号可以直接当日志关键字；手机号和姓名在日志里是打码的，只有配置了 H+ 登录态（`HLJ_HPLUS_COOKIE` 或 `HLJ_HPLUS_TOKEN`）才能换成 userId 再查。

## 本机耦合是怎么处理的

仓库里**不提交**任何 `/Users/<user>/...`、用户专属安装路径、固定中转站 IP 或密钥。
所有机器相关值在 `install.sh` 运行时探测并渲染，明细见 [docs/PORTABILITY.md](docs/PORTABILITY.md)。

`tests/test_portability.py` 会扫描仓库，出现以下内容即失败：

- `/Users/<name>`、`/Applications/<app>`、`/opt/homebrew/...`
- 固定公网 IP（如旧中转站地址）
- 硬编码密钥

## 任务面板

```bash
python3 scripts/run_dashboard.py      # http://127.0.0.1:9120
```

## 常见问题

**企业微信显示 connected，但机器人不回复？**
`connected` 只代表 WebSocket 通了，模型链路是独立的中转站 HTTP 请求。用 `./doctor.sh --network`
和 `curl` 直接打 `$HLJ_RELAY_BASE_URL/chat/completions` 区分。

**怎么确认切换真的发生了？**
Worker 任务目录里看 `provider-fallback.json`（从哪条线切到哪条）和 `provider-route.json`
（最终产出结果的线路）。任务时间线里也会出现“自动切换备用线路”的进度。

**ZCode 报 `write EPIPE` / Hermes 报 502？**
两边都指向同一个中转站故障。先用 Hermes 的 venv 直接调用中转站复现，再查中转站进程和上游 key。
`EPIPE` 是服务端在接收大请求体时断开，不是 ZCode 自身崩溃。

**同一个 Bot 能启动两个 gateway 吗？**
不能。企业微信智能机器人同一时间只允许一个 WebSocket 连接。迁移时先 `./stop.sh` 旧的，再启动新的。

**9120 端口被占用？**
旧的服务可能还在跑。`HLJ_WORKER_DASHBOARD_PORT=9121 ./dashboard.sh`，或先停掉旧进程。
`./status.sh` 会读取 `.env` 里的端口。

**第一次 `./install.sh` 或 `./start.sh` 要等几分钟？**
Hermes 第一次在某个 profile 里运行时，会先往这个 profile 铺自己的运行环境（本机实测数百 MB，
需要联网下载依赖），之后不再重复。想先看安装会做什么，用 `python3 scripts/setup_home.py --home <dir> --dry-run`，它不执行 Hermes、不写文件。

**没有代码快照会怎样？**
Worker 仍可基于 SLS 日志给出结论，但会明确标注"代码证据缺失"。把仓库快照放到
`repos/` 或设置 `HLJ_REPO_ROOT` 即可。

## 安全

- `.env`、任务库、`codex-home`、`zcode-data` 权限均为 `600/700`，且被 `.gitignore` 排除。
- 花名名单和企微 ID 在 `config/private/*.yaml`，同样被 `.gitignore` 排除；单测会确认仓库里没有企微 ID。
- Worker 子进程只继承白名单环境变量（`GLM_API_KEY`、`HLJ_HPLUS_*`），不会拿到整份环境。
- 日志与报告在落盘前会脱敏手机号、身份证、token。
- 提交前请运行 `./scripts/audit-local-refs.sh` 和 `python3 -m unittest discover -s tests`。

## 发布注意

仓库里有公司接口域名、表名和排障方法。真实的企微 ID、花名名单和客户身份信息已经移出或打码，
是否公开请按公司规定判断。
提交前确认：

```bash
./scripts/audit-local-refs.sh
grep -rnE 'sk-[A-Za-z0-9]{16,}' . || true
```

## 推送到 GitHub

```bash
git remote add origin git@github.com:<org>/hermes-hlj.git
git push -u origin main
```

没有 SSH key 时用 HTTPS + PAT：

```bash
git remote add origin https://github.com/<org>/hermes-hlj.git
git push -u origin main   # 用户名填 GitHub 账号，密码填 PAT
```

## License

MIT，见 [LICENSE](LICENSE)。上游 Hermes Agent 为 NousResearch 的 MIT 项目；
`skills/technical-writing` 保留其原始 LICENSE。

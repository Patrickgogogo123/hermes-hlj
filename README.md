# hermes-hlj

HLJ 排障的 **bot 小队**。五个 bot 在一块本机面板里接力：M4 在无影云里读两个反馈群，把同事说的话切成事项派出去；
Qwen、DS、GLM 各自独立查日志、数仓和代码，各交一份报告；GLM 5.4 对照三份报告裁定，写好两段稿子，推送或者等你确认。
面板的样式和交互照 Orca 的 bot 模式做，不依赖任何聊天框架。

> **能跑，但还不是全自动。** 五个 bot 真的调模型、查日志、查数仓、读代码、交报告、裁定、写两段稿子并等你确认推送；
> M4 还读不到无影云里的反馈群（要你把群里的消息贴给它），定时扫描也还没接上。做到哪了见[现在做到哪](#现在做到哪)。

> 仓库名里的 hermes 是历史遗留：这套流水线最初挂在 Hermes 下接企业微信消息，现在入口只有面板。

> 不是安装包，也不是 Docker 镜像。就是普通的 GitHub 项目：`git clone` → `./install.sh` → `./init.sh` → `./start.sh`。
> bot 小队已经合进默认分支 `main`，直接 clone 就是这条线；开发中的版本在 `feat/bots-runner`。

## 想做成什么

```
你在 M4 的聊天里说一声，或者定时到点
  └─ M4 ──────── 截图 → 读屏 → 滚一屏 → 等画面停稳 ──► 新消息入库 ──► 切成事项 ──► 派发
                                                               │
                 ┌─────────────────────────────────────────────┤
              Qwen（自己的聊天）   DS（自己的聊天）   GLM（自己的聊天）
              查日志、查数仓、读代码，各交一份报告，互相看不到
                 └──────────────────────┬──────────────────────┘
                                     GLM 5.4 ── 对照三份报告裁定 ── 写两段稿子 ── 校验 ── 推送或等你确认
```

任何一步卡住，这件事就变成「需要你」：有提问卡等你回答、有稿子等你确认，或者缺密钥、缺权限。
谁接着谁，靠脚本和事项表，不靠 bot 之间互相喊话。

## 五个 bot

| id | 名字 | 模型 | 干什么 |
|---|---|---|---|
| `m4` | M4 | `MiniMax-M4` | 采集与分发：在无影云里扫两个反馈群，切成事项并派出去 |
| `qwen` | Qwen | `MiniMax-M3.1-Flash` | 定位：独立查日志、查数仓、读代码 |
| `ds` | DS | `deepseek-v4.1-flash-1017` | 定位：同上 |
| `glm` | GLM | `glm-5.3-flash` | 定位：同上 |
| `glm54` | GLM 5.4 | `glm-5.4` | 裁定：对照三份报告裁定，写稿并推送 |

三个定位员互相看不到对方的报告，裁判看得到全部。每个 bot 怎么做事写在 `plugins/hlj-team/bots/<id>/SOUL.md`：
我是谁、我怎么干活、我从不做什么。

## 定下来的几件事

- **三个定位员各自独立查完，裁判对照三份报告裁定。** 不让它们先商量出一个答案。
- **只从无影云里读，不碰桌面版的企业微信。** 读群这件事由面板自己操作无影云的窗口来做，不依赖 ZCode 或 Orca。
- **页面上只留 bot 小队。** 原来的任务看板从页面移走，代码和接口都保留。
- **裁定之后自动推回群，默认先等你确认。** 推群是对外动作。`HLJ_BOT_PUSH=ask`（默认）时稿子停在「待推送」，
  第一条真实的消息要你看过才发；之后可以改成 `auto`。
- **M4 手动和定时都能触发，定时默认暂停。** 每隔几小时扫一轮，只在 9 点到 21 点之间，只在面板运行时触发。

这些是设计上的决定。除「面板自己操作无影云」（第 4 步）和「定时扫描」，其余都已落地。

## 现在做到哪

分五步做，每步测试全绿才提交。

| 步 | 内容 | 状态 |
|---|---|---|
| 1 | 数据层和视图推导：`botstore.py`、`bots/`、`botview.py` | 完成 |
| 2 | 页面：侧栏、聊天、事项、右栏、演示模式；一轮对话怎么开始、怎么停、怎么收尾 | 完成 |
| 3 | 调模型、一轮对话的执行器、定位和裁判的工具、派发和汇合 | 完成 |
| 4 | 面板自己操作无影云，M4 的工具，读到的消息入库 | 未开始 |
| 5 | 推送开关生效、定时扫描、安装和体检、文档 | 部分完成：推送开关已生效，安装、体检和文档已有，定时扫描未接 |

所以现在的实际情况是：

- 页面、演示模式、图片上传、给事项写评论、把事项标记完成或取消，都可以用，有测试。
- **对 bot 说话，它会真的去查。** 三个定位员各自查日志、查数仓、读代码，交报告或者向你提问；裁判对照三份报告裁定，写好两段稿子。
  回合预算用完时会被点名把报告交上来，不会把已经查到的东西丢掉。
- **报告和裁定带结构化的缺口。** 定位员写「证据不足」必须列出缺什么、怎么补上；裁判判「资料不足」也一样，页面上直接列出还缺哪些信息。
- **会往群里推。** `HLJ_BOT_PUSH=ask`（默认）时两段稿子停在「待推送」，你确认后才发；两个群机器人都配好并设成 `auto` 才自动发。
- **M4 读不到无影云窗口，也读不到反馈群。** 把群里的消息贴给它，它用 `make_item` 建成事项并派给三个定位员。
- 右栏「自动化」卡片上的按钮还不生效：定时扫描没有触发器，只有手动触发。
- 三把模型密钥由 `./init.sh` 逐项问；`./doctor.sh` 不检查它们，`python3 scripts/deploy_check.py` 会各真的查一次。

## 现在就能看的：演示模式

```bash
python3 plugins/hlj-team/dashboard.py --demo                        # http://127.0.0.1:9120
python3 plugins/hlj-team/dashboard.py --demo --port 9121            # 9120 被占用时换端口
python3 plugins/hlj-team/dashboard.py --demo --snapshot out.html    # 把演示页存成一个 HTML 文件
```

演示回放六件事项，内容都是编的：走完全程并已推送的、等你确认推送的、定位员提问待答的、裁判失败的、进行中的、重复被取消的。
演示模式拒收一切写操作。它和真实运行读的是同一套数据结构，所以演示里看到的就是以后真实运行的样子。

## 环境要求

完整的准备清单（每项的检查命令、怎么装、缺了是什么报错、要能访问哪些地址）见
[docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)。下面是摘要。

| 依赖 | 说明 |
|---|---|
| macOS / Linux | macOS 是主要目标。Linux 上安装脚本和自检已在容器里跑通；Worker 在 Linux 上未验证，且 ZCode 没有 Linux 版，只能走 Codex |
| `git` | clone 本仓库 |
| `python3` 3.9+ | 跑本仓库的安装、体检、面板和 Worker；只用标准库 |
| ZCode（推荐） | 默认 Worker 引擎；从已安装的 `/Applications/ZCode.app` 自动探测 |
| Node 22.13+ | ZCode 命令行用到了 `node:sqlite`，Node 20 起不来（实测 26 可用、20 不行）。安装器在 PATH、`~/.local/share/zcode-node`、`/usr/local`、`/opt/homebrew` 里挑第一个能启动 ZCode 的 Node |
| Codex CLI（可选） | 没有 ZCode 时的回退引擎，`npm i -g @openai/codex` |
| 代码快照（可选） | 只读目录，用于代码级定位；没有时 Worker 只依据日志 |
| 三个模型密钥 | bot 小队现在就要：`MINIMAX_API_KEY`（M4、Qwen）、`DASHSCOPE_API_KEY`（DS）、`ZHIPU_API_KEY`（GLM、GLM 5.4）。仓库不带，`./init.sh` 会逐项问，写进 `~/.hlj/.env` |
| AgentScope 查询密钥 | 排障必需。仓库不带，每台机器导入一次，见[日志查询密钥](#日志查询密钥) |

ZCode、Node、Codex 三行只有原来的流水线用得到；bot 小队直接调模型接口，不需要它们。

## 快速开始

只看页面不需要安装：`./start.sh` 就能起来。下面是让 bot 小队真的能查的完整步骤。

```bash
git clone https://github.com/Patrickgogogo123/hermes-hlj.git hermes-hlj
cd hermes-hlj

./install.sh                 # 探测本机路径和引擎，写入 ~/.hlj
./init.sh                    # 逐项问：五个 bot 的模型、三把模型密钥、SLS 查询密钥、数仓账号、代码目录，并把代码拉下来
./init.sh --verify           # 可选：再跑一遍部署体检，日志、数仓、GitLab、代码快照各真的查一次
./start.sh                   # 前台启动面板：http://127.0.0.1:9120
```

想跟开发中的版本，用 `git clone -b feat/bots-runner …`；`main` 是已经合入的稳定点。
`./init.sh` 只问缺的东西，已经配好的不动；输入时不回显，写进 `~/.hlj/.env`（权限 600），值从不打印。
它可以从另一台机器的 home 取默认值（`./init.sh --from-home ~/.hlj`），也可以照着某个目录里已有的仓库地址拉代码（`./init.sh --repos-from <dir>`）。
`./doctor.sh` 回答「这个 home 装好了没有」；`python3 scripts/deploy_check.py` 回答「小队真的查得到东西吗」，退出码 0 表示每个通道都答了话。

想装到独立目录，这些脚本都认 `HLJ_HOME`：

```bash
HLJ_HOME=/path/to/home ./install.sh
HLJ_HOME=/path/to/home ./init.sh
HLJ_HOME=/path/to/home ./doctor.sh
HLJ_HOME=/path/to/home ./start.sh
```

从旧目录（Hermes 时期的 `~/.hermes-hlj` 等）迁过来：

```bash
./install.sh --adopt-from ~/.hermes-hlj
```

它做两件事，旧目录原样不动：本仓库用得到的键里，新 `.env` 还空着或仍是模板默认值的，换成旧目录的值（新 `.env` 里手改过的不动）；
把任务库和每个任务的目录复制过来。
迁移之后，旧目录里「运行中」的任务会停在原地。它们在页面上已经看不到，只能通过接口停止（`POST /api/tasks/<id>/stop`）或重新启动（`POST /api/tasks/<id>/restart`）。

## 页面

- **主界面是自上而下的流程图**：M4 采集分发在上，Qwen、DS、GLM 三个定位员居中，GLM 5.4 裁定推送在下，用波浪形管道串起来。
  每个节点写着它正在做什么——「正在回复」「等裁定」「已裁定」，空闲时是它的职责。没有任何 bot 会显示成在等人回答。
- **点开一个 bot** 是右侧抽屉：它和别的 bot 说的话，按事项分段。每一轮一行状态：思考中、处理中、已工作多久；展开能看到这一轮调用了哪些工具。
- **左栏**是「事项」，按需要你、进行中、等待中、已计划分组。
- **事项视图**把一件事摊开：提问和截图、三份报告、裁定、待推送的稿子、经过、评论。你可以评论、标记完成、取消；
  取消时正在为它干活的 bot 会停下来。
- 页面无构建、无 CDN，只用 Python 标准库；只绑 `127.0.0.1`，接口只接受面板页面自己发出的请求。窗口窄时左右两栏变成抽屉。

## 事项

bot 的工作都记在事项上。状态只有六种：已计划、进行中、等待中、需要你、已完成、已取消。

- **需要你**是唯一的暂停点：bot 的提问没答、稿子待确认，或者模型额度用完这类它自己解决不了的事。
  左栏「事项」旁的数字就是在等你的件数。
- 一件事上挂着它的经过：谁建的、交给了谁、谁交了报告、裁定是什么、推送了没有。
- 每一轮对话是一个进程。面板重启不影响正在跑的回合；进程没了，这一轮按中断收尾，不会永远停在「思考中」。

## 目录结构

```
.
├── install.sh              # 一次性安装 / 升级
├── init.sh                 # 逐项问仓库带不了的东西：模型、密钥、代码目录
├── start.sh                # 前台启动面板
├── status.sh               # 任务数、面板是否在跑
├── doctor.sh               # 预检：这个 home 装好了没有
├── plugins/hlj-team/
│   ├── dashboard.py        # 面板的本地接口
│   ├── panel_page.py       # 页面本身，一份 HTML
│   ├── botstore.py         # bot 小队的库：事项、聊天、回合
│   ├── botview.py          # 从库里的记录推出页面看到的样子
│   ├── bothost.py          # 一轮对话怎么开始、怎么停、怎么收尾
│   ├── botdemo.py          # 演示模式的数据
│   ├── bots/               # 五个 bot 的 SOUL.md
│   ├── launcher.py         # 原流水线：建任务、起进程、追问、停止
│   ├── runview.py          # 原流水线：每个 agent 走到哪一步
│   ├── store.py            # 原流水线的任务库
│   ├── bin/                # worker.py、supervisor.py
│   ├── triage.py           # 原流水线的三模型定位
│   └── skills/             # hlj-db-query、sls-log-query
├── skills/                 # hlj-sls-troubleshooting、technical-writing
├── docs/                   # REQUIREMENTS、PORTABILITY、TRIAGE、PIPELINE
├── scripts/                # setup_home / doctor / run_dashboard / init_env / deploy_check / 审计
├── tests/
└── repos/                  # 代码快照挂载点（默认空）
```

安装后的运行时目录：

```
$HLJ_HOME/
├── .env                    # 密钥，权限 600
├── repos/                  # 代码快照（HLJ_REPO_ROOT）
└── hlj-team/
    ├── install-manifest.json   # install.sh 探测到的路径
    ├── bots.sqlite3        # bot 小队：事项、聊天、回合
    ├── items/              # 每件事一个目录，截图留在这里
    ├── bots/               # 每个 bot 一个目录：bot.json；assets/ 里放头像
    ├── tasks.sqlite3       # 原流水线的任务库
    ├── work/               # 每个任务的产物
    ├── logs/               # Worker 日志和每一轮对话的日志
    ├── attachments/        # 面板上传的截图
    ├── worker-home/        # Worker 的隔离 HOME
    ├── codex-home/         # Codex 隔离 home + config.toml
    └── zcode-data/         # ZCode provider 配置（含 key，权限 600）
```

## 配置

按机器不同而不同的配置只有一处，不在仓库里：`$HLJ_HOME/.env`。完整列表见 [.env.example](.env.example)。

bot 小队用到的：

| 变量 | 必填 | 说明 |
|---|---|---|
| `MINIMAX_API_KEY` | M4、Qwen 要用 | MiniMax 的密钥 |
| `DASHSCOPE_API_KEY` | DS 要用 | 阿里云百炼的密钥 |
| `ZHIPU_API_KEY` | GLM、GLM 5.4 要用 | 智谱的密钥 |
| `HLJ_BOT_PUSH` | 否 | 裁定之后怎么推：`ask`（默认，等你确认）、`auto`（直接推）、`off`（不推） |
| `HLJ_BOT_<ID>_MODEL` | 否 | 给某个 bot 换模型，例如 `HLJ_BOT_QWEN_MODEL` |
| `HLJ_FEEDBACK_WEBHOOK_URL` / `HLJ_DEEP_WEBHOOK_URL` | 否 | 两个群的机器人地址 |

名字、头像、模型也可以在 `$HLJ_HOME/hlj-team/bots/<id>/bot.json` 里改；头像图片放 `bots/assets/<id>.svg` 或 `.png`，
没有就用名字的首字母。页面只说某把密钥有没有配上，从不显示它的值。缺什么，打开面板时顶栏会按变量名列出来。

原来的流水线用到的：

| 变量 | 必填 | 说明 |
|---|---|---|
| `HLJ_RELAY_BASE_URL` / `GLM_API_KEY` | 否 | OpenAI 兼容中转站（结尾 `/v1`）和 key。留空时 ZCode 引擎直接用桌面版 ZCode 的模型设置 |
| `DEEPSEEK_API_KEY` | 否 | 备用线路；不填则关闭自动切换 |
| `HLJ_WORKER_MODEL` | 否 | 默认 `glm-5.3` |
| `HLJ_RELAY_WIRE_API` | 否 | 仅 Codex 使用：`chat` 或 `responses` |
| `HLJ_WORKER_TIMEOUT` | 否 | 单个任务的上限（秒），默认 `2700` |
| `HLJ_HPLUS_COOKIE` / `HLJ_HPLUS_TOKEN` | 否 | H+ 客资实时查询 |
| `HLJ_DWS_HOST` / `HLJ_DWS_PORT` / `HLJ_DWS_USER` / `HLJ_DWS_PASSWORD` | 否 | 数仓只读账号，见[数仓查表](#数仓查表) |
| `HLJ_SUPERVISOR_MAX_ROUNDS` | 否 | 独立复核，默认 `0`（关闭），见[独立复核](docs/PIPELINE.md#独立复核默认关闭) |
| `HLJ_ESCALATION_CONFIDENCE_THRESHOLD` | 否 | 复核置信度低于它时交给 MCode 重分析，默认 `0.7`，见 [MCode](docs/PIPELINE.md#复核置信度低时mcode-独立重分析) |
| `HLJ_TRIAGE_MODE` | 否 | 三模型定位，`auto` / `on` / `off`，见 [docs/TRIAGE.md](docs/TRIAGE.md) |
| `HLJ_PANEL_HOST` / `HLJ_PANEL_PORT` | 否 | 默认 `127.0.0.1` / `9120` |

## 日志查询密钥

AgentScope 网关从 2026-11-24 起校验一把团队共享的查询密钥，仓库里不带它。每台机器导入一次（交互式输入，不进 shell 历史）：

```bash
python3 plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py import
```

密钥落在 `~/.config/hlj-ai-agents/agent-scope-sls-key`（目录 700、文件 600）；也可以改用环境变量 `AGENT_SCOPE_SLS_API_KEY`。
`./doctor.sh` 会检查它。没有密钥时查询一律 `401 SLS_QUERY_UNAUTHORIZED`，任务以 `SLS_QUERY_FAILED` 结束。

## 数仓查表

Worker 可以用 `skills/hlj-db-query` 查业务库在数仓里的**副本**（`emr_dlf.hlj_ods.*`），用来核对某个客户、订单、单据在库里的状态、归属和记录。副本每天凌晨同步一次：**当天发生的数据看不到**，所以它补的是日志之外的"库里当时是什么样"，实时的客资仍在 H+ 查询那一侧。

- 账号用数仓的只读账号，写进 `$HLJ_HOME/.env` 的 `HLJ_DWS_HOST` / `HLJ_DWS_PORT` / `HLJ_DWS_USER` / `HLJ_DWS_PASSWORD`；主机、用户、密码三项齐全才启用，缺任何一项查表工具都报"未配置"。账号本身对业务数据只有查询权限。
- 密码和日志查询密钥走同一条路：只在内存里传给 Worker 子进程，不进仓库、日志和报告。
- 脚本自己再拦一层：只放行单条 `SELECT`（或 `WITH … SELECT`），只能查 `emr_dlf` 下的副本表，每次最多 200 行、30 秒，每个任务最多 25 次；输出里的手机号、身份证、令牌已打码。
- 每次结果开头带所用表的"数据截至"时间。**数仓里查不到，不等于没有入库**，可能只是还没同步。
- 本机 `python3` 需要装了 `pymysql`。

用法见 [skills/hlj-db-query/SKILL.md](plugins/hlj-team/skills/hlj-db-query/SKILL.md)。

## 原来的流水线

在这之前，这个仓库是一条排障流水线：面板对话框提问，ZCode / Codex 作为后台 Worker 排查，结论回到面板。

- 代码都在：`launcher.py`、`bin/worker.py`、`bin/supervisor.py`、`store.py`、`triage.py`、`runview.py` 和它们的测试。
  `/api/tasks*` 接口也保留，只是页面上不再有入口。
- 它怎么工作、怎么配置，见 [docs/PIPELINE.md](docs/PIPELINE.md)。

## 常见问题

**发了消息，bot 没回答，这一轮显示「回合没有启动」？**
先看顶栏列出了缺哪个变量名，多半是三把模型密钥没配：跑 `./init.sh` 补上再发一次。你的话留在聊天里，不会丢。
想确认整条链路通不通，跑 `python3 scripts/deploy_check.py`。

**顶栏写着「五个 bot 都没有配置模型密钥」？**
在 `~/.hlj/.env` 里写上三把密钥（见[配置](#配置)），刷新页面即可。顶栏只说缺哪个变量名。

**想先看看做出来是什么样？**
`python3 plugins/hlj-team/dashboard.py --demo --port 9121`。

**9120 端口被占用？**
旧的面板可能还在跑。`HLJ_PANEL_PORT=9121 ./start.sh`，或先停掉旧进程。`./status.sh` 会读取 `.env` 里的端口。

**没有代码快照会怎样？**
原流水线的 Worker 仍可基于 SLS 日志给出结论，但会明确标注"代码证据缺失"；以后的定位 bot 也一样。
把仓库快照放到 `$HLJ_HOME/repos` 或设置 `HLJ_REPO_ROOT` 即可。

**会把结论推到群里吗？**
会，但默认先等你确认：`HLJ_BOT_PUSH=ask`（默认）时两段稿子停在「待推送」，你点「推送」才发到两个群机器人。
两个群机器人的地址都配好、并把 `HLJ_BOT_PUSH` 改成 `auto` 之后才自动发；`off` 是只记录不推。

## 安全

- `.env`、任务库、`bots.sqlite3`、`worker-home`、`codex-home`、`zcode-data`、上传的截图权限均为 `600/700`，且被 `.gitignore` 排除。
- 面板只绑 `127.0.0.1`；写接口必须带面板页面自己的请求头且同源，别的网页打不到它。
- 模型密钥只以变量名出现在页面上。值不进任何接口、记录和日志，有测试盯着。
- Worker 子进程只继承白名单环境变量（`GLM_API_KEY`、`HLJ_HPLUS_*`，以及只在内存里传递的日志查询密钥 `AGENT_SCOPE_SLS_API_KEY` 和数仓只读账号 `HLJ_DWS_*`，供 Worker 自查日志和查表用），不会拿到整份环境。
- 日志与报告在落盘前会脱敏手机号、身份证、token。
- 仓库里现在没有任何代码截屏或读聊天软件的窗口。第 4 步给 M4 加上操作无影云的能力时，只认无影云这一个应用：
  事件只发给它，从不全局发；窗口不在屏幕上或坐标出界就拒绝执行；从不碰桌面版的企业微信。
- 提交前请运行 `./scripts/audit-local-refs.sh` 和 `python3 -m unittest discover -s tests -p 'test_*.py'`。

## 发布注意

仓库里有公司接口域名、表名和排障方法。客户身份信息已经移出或打码，是否公开请按公司规定判断。
提交前确认：

```bash
./scripts/audit-local-refs.sh
grep -rnE 'sk-[A-Za-z0-9]{16,}' . || true
```

## 开发

```bash
python3 -m unittest discover -s tests -p 'test_*.py'   # 全量测试，不到一分钟；装了 node 会顺带检查页面脚本
./scripts/audit-local-refs.sh                          # 仓库里不该有本机路径
```

提交前两个都跑。

## License

MIT，见 [LICENSE](LICENSE)。`skills/technical-writing` 保留其原始 LICENSE（MIT，RainbowBird）。

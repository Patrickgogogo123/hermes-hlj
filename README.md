# hermes-hlj

HLJ 排障流水线：**在本机面板里提问，ZCode / Codex 作为后台 Worker 排查，结论回到面板**。
不依赖任何聊天框架；clone 到一台机器后跑三个脚本即可启动。

> 仓库名里的 hermes 是历史遗留：这套流水线最初挂在 Hermes 下接企业微信消息，现在入口只有面板。

> 不是安装包，也不是 Docker 镜像。就是普通的 GitHub 项目：`git clone` → `./install.sh` → `./start.sh`。

## 它做什么

```
面板对话框（http://127.0.0.1:9120）
   │  提问、追问、附图
   ▼
任务库 ──► 启动器 ──► supervisor ──► 隔离 Worker（ZCode 优先，缺失时回退 Codex）
   ▲                                             ├─ 取证：只读 SLS 日志（经 AgentScope 网关）→ 数仓副本 → 代码快照检索
   │                                             ├─ 主分析：报告里给类别、原因、位置和 0～1 的置信度
   │                                             ├─ 校验：固定规则 + 标识符核对，不过就回同一会话修
   │                                             ├─ 三模型定位；独立复核（默认关）；复核置信度低时 MCode 重分析
   │                                             └─ 结案：结论写回任务记录
   └── 面板每秒读进度，把每个 agent 走到哪一步画出来
```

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
| AgentScope 查询密钥 | 排障必需。仓库不带，每台机器导入一次，见[日志查询密钥](#日志查询密钥) |

## 快速开始

```bash
git clone <this-repo> hermes-hlj
cd hermes-hlj

./install.sh                 # 探测本机路径和引擎，写入 ~/.hlj
$EDITOR ~/.hlj/.env          # 需要的密钥；用桌面版 ZCode 的模型设置时，中转站两项留空即可
./install.sh                 # 再跑一次：按 .env 生成 Worker 引擎配置
python3 plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py import   # 每台机器一次：导入查询密钥
./doctor.sh                  # 预检；加 --network 可探测中转站端口
./start.sh                   # 前台启动面板：http://127.0.0.1:9120
```

想装到独立目录，三个脚本都认 `HLJ_HOME`：

```bash
HLJ_HOME=/path/to/home ./install.sh
HLJ_HOME=/path/to/home ./doctor.sh
HLJ_HOME=/path/to/home ./start.sh
```

从旧目录（Hermes 时期的 `~/.hermes-hlj` 等）迁过来：

```bash
./install.sh --adopt-from ~/.hermes-hlj
```

它做两件事，旧目录原样不动：本仓库用得到的键里，新 `.env` 还空着或仍是模板默认值的，换成旧目录的值（新 `.env` 里手改过的不动）；
把任务库和每个任务的目录复制过来。
迁移之后旧目录里的「运行中」任务在面板里会显示「进程已离线」，按需停止或重新启动。

## 目录结构

```
.
├── install.sh              # 一次性安装 / 升级
├── start.sh                # 前台启动面板
├── status.sh               # 任务数、面板是否在跑
├── doctor.sh               # 预检
├── plugins/hlj-team/
│   ├── launcher.py         # 建任务、起进程、追问、停止、就绪检查
│   ├── dashboard.py        # 面板页面和本地接口
│   ├── runview.py          # 从任务记录推出每个 agent 的状态
│   ├── store.py            # 任务库
│   ├── bin/                # worker.py、supervisor.py
│   ├── triage.py           # 三模型定位
│   └── skills/             # hlj-sls-troubleshooting、hlj-db-query、sls-log-query
├── skills/                 # technical-writing
├── scripts/                # setup_home / doctor / run_dashboard / 审计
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
    ├── tasks.sqlite3       # 任务库
    ├── work/               # 每个任务的产物
    ├── logs/               # 每个任务的 Worker 日志
    ├── attachments/        # 面板上传的截图
    ├── worker-home/        # Worker 的隔离 HOME
    ├── codex-home/         # Codex 隔离 home + config.toml
    └── zcode-data/         # ZCode provider 配置（含 key，权限 600）
```

## 任务面板

```bash
./start.sh                                     # http://127.0.0.1:9120
python3 plugins/hlj-team/dashboard.py --demo   # 演示：按真实流程回放九条任务，拒收一切写操作
```

- **左栏**是任务列表，按状态筛选。**中间**每个问题一行，横排流水线的八步——建任务、取证、主分析、校验、三模型定位、独立复核、MCode 重分析、结案——按任务记录里的真实状态着色：进行中、完成、未开启、未采纳、有疑点、中断、失败。校验没过重跑、低置信才走的 MCode，都照实际发生的情况画。
- **右栏**是这条任务的对话：谁问的、每个 agent 依次说了什么、最后的结论和研发报告。
- **输入框**就是入口。新问题可以带类型、服务、环境、关键字、时间窗和截图；任务结束后可以在原会话里追问；运行中收起。发送前会显示引擎是否就绪；缺代码快照、缺查询密钥这类不拦任务的提醒常驻在顶栏。
- 结论只留在面板里，不发到任何群。任务进程没了（重启、被杀）会标「进程已离线」，可以停止或重新启动。
- 页面无构建、无 CDN，只用 Python 标准库；只绑 `127.0.0.1`，接口只接受面板页面自己发出的请求。

## 关键配置

按机器不同而不同的配置只有一处，不在仓库里：`$HLJ_HOME/.env`。完整列表见 [.env.example](.env.example)。

| 变量 | 必填 | 说明 |
|---|---|---|
| `HLJ_RELAY_BASE_URL` / `GLM_API_KEY` | 否 | OpenAI 兼容中转站（结尾 `/v1`）和 key。留空时 ZCode 引擎直接用桌面版 ZCode 的模型设置 |
| `DEEPSEEK_API_KEY` | 否 | 备用线路；不填则关闭自动切换 |
| `HLJ_WORKER_MODEL` | 否 | 默认 `glm-5.3` |
| `HLJ_RELAY_WIRE_API` | 否 | 仅 Codex 使用：`chat` 或 `responses` |
| `HLJ_WORKER_TIMEOUT` | 否 | 单个任务的上限（秒），默认 `2700` |
| `HLJ_HPLUS_COOKIE` / `HLJ_HPLUS_TOKEN` | 否 | H+ 客资实时查询 |
| `HLJ_DWS_HOST` / `HLJ_DWS_PORT` / `HLJ_DWS_USER` / `HLJ_DWS_PASSWORD` | 否 | 数仓只读账号，见[数仓查表](#数仓查表) |
| `HLJ_SUPERVISOR_MAX_ROUNDS` | 否 | 独立复核，默认 `0`（关闭），见[独立复核](#独立复核默认关闭) |
| `HLJ_ESCALATION_CONFIDENCE_THRESHOLD` | 否 | 复核置信度低于它时交给 MCode 重分析，默认 `0.7`，见 [MCode](#复核置信度低时mcode-独立重分析) |
| `HLJ_TRIAGE_MODE` | 否 | 三模型定位，`auto` / `on` / `off`，见 [docs/TRIAGE.md](docs/TRIAGE.md) |
| `HLJ_PANEL_HOST` / `HLJ_PANEL_PORT` | 否 | 默认 `127.0.0.1` / `9120` |
| `HLJ_FEEDBACK_WEBHOOK_URL` / `HLJ_DEEP_WEBHOOK_URL` | 否 | 群机器人。面板建的任务不带收件群，用不到 |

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

## Worker 引擎

安装时自动探测，优先级：

1. `.env` 里的 `HLJ_ZCODE_BIN` + `HLJ_ZCODE_NODE_BIN`
2. `/Applications/ZCode.app` 里的 `zcode.cjs` + 第一个能启动它的 Node
3. `HLJ_CODEX_BIN` / PATH 中的 `codex`

模型设置跟着 `.env`：

- 填了中转站（`HLJ_RELAY_BASE_URL` + `GLM_API_KEY`）：安装器生成一份指向中转站的 provider 配置。
- 留空：安装器把**桌面版 ZCode 的模型设置复制一份**到 `$HLJ_HOME/hlj-team/zcode-data/provider_config.json`，只留一个提供商、默认模型和思考档位。这份文件带着那个提供商的 key，权限 600，只留在本机。

已有的引擎配置不会被覆盖；改了 `.env` 里的中转站或模型后，跑 `./install.sh --force` 重新生成。

ZCode 是当前生产使用的引擎，行为最接近原实现。Codex 是回退项，注意它从 0.158 起只支持
`/v1/responses`；如果你的中转站只有 `chat/completions`，请使用 ZCode。

## 故障自动切换

主中转站故障时，Worker 会切到 DeepSeek：主线路失败后，下一次尝试改走 `https://api.deepseek.com/v1` + `deepseek-chat`，
产物是 `provider-fallback.json`、`provider-route.json`。面板上这次任务的主分析下面会标出实际用的模型和线路。

触发切换的是**线路级错误**：502、空流、超时、认证失败、额度不足、模型不可用。
协议错误（缺少技能、输出格式不对、会话不存在）不会切换，避免把真正的任务问题掩盖掉。

配置只需要在 `.env` 里加：

```bash
DEEPSEEK_API_KEY=sk-...
```

`./doctor.sh` 会显示备用线路是否已生成。注意两点：

- DeepSeek 的工具调用能力和 GLM 不完全一致，复杂代码检索任务切过去后质量可能下降；
- 切换会重新读取完整上下文，Prompt Cache 失效，成本会上升。

## 结论写下来之前的两道检查

Worker 的结论在写回任务记录之前依次过两道关，都在 worker 里完成：

1. **运行时规则**：两段式输出、长度上限、按任务类型必须有的要素。排障报告要有线索、类别（四选一）、当天故障时间线、反证清单、根因或假设、影响、建议，以及单独一行的置信度（0 到 1 的小数，只校验格式和范围，不按数值做任何事）。不能有"任务未完成"这类占位话。
2. **标识符核对**：报告里引用的订单号、traceId、userId 必须能在本次任务拿到的日志、请求和代码资料里找到，防止编造。

同一条规则还拦两样东西，用的是固定规则而不是模型：

- **泄密**：报告里出现密钥、登录令牌、完整手机号或身份证号。判法就是脱敏本身——脱敏会改写的内容一律算泄密，所以两边永远不会口径不一。
- **危险建议**：让顾问直接改库、删数据、在线上执行写操作。这类建议改成交给研发处理。

没通过时把修改要求交回同一个会话修，最多 2 轮；仍不过，任务判失败，面板上只显示失败原因。
复核不过的第一轮，会先让同一个会话写一段不超过 150 字的反思（哪些结论缺证据、修正前先核实什么），修复要求连同这段反思一起发回；反思存在 `workdir/reflection.json`，`verification-attempts.json` 里也留了记录。

### 独立复核（默认关闭）

还有第三道可选的关：一个没参与分析的新会话，只拿到原始问题、证据和这份结果再审一遍。**默认关闭**，因为它没有在真实任务上跑过，也没有证据表明它拦下过错；泄密和危险建议已经由上面的固定规则负责。打开后每次任务要多花一轮模型调用。

| 配置 | 作用 |
|---|---|
| `HLJ_SUPERVISOR_MAX_ROUNDS` | 默认 `0`（关闭）。填 `1` 打开：复核不过时回原会话修 1 轮，仍不过就不当结论发布 |
| `HLJ_SUPERVISOR_STRICTNESS` | `lenient`（默认）只在结论与证据矛盾、答非所问、泄密、危险建议时报不过，并可把摘要改通顺（改写稿要重新过前两道检查才采用）；`strict` 按全部标准判，不改写 |

改 `$HLJ_HOME/.env` 里的值，下一次任务生效。打开后在面板的任务对话里看结论卡上的复核结论，或看 `verification-attempts.json` 和 `final-result.json`，再决定要不要换成 `strict`。

## 复核置信度低时：MCode 独立重分析

复核员的裁决里带一个 `confidence`（0 到 1）。低于阈值时，Worker 在结案前把这次任务交给 MiniMax MCode
做一次**独立重分析**：新开一个无头会话（`mcode exec`），只给原始请求、日志和代码证据，不给上一轮结论。
MCode 的结果要过和第一轮一样的两道关——运行时规则和标识符核对，再加一次独立复核——才会顶替原结果。

**它看不到上一轮写了什么。** 重分析不在任务目录里跑：Worker 另建一个私有目录，只放第一轮开始时就有的
输入（`request.json`、日志和 H+ 查询结果、技能、附件截图）；任务目录里第一轮留下的东西一样都不带
（修复过一轮的话，`verification-attempts.json` 里就存着上一轮的结论）。跑完，这个目录连同 MCode 写进去的
东西一起删除。

任何一步不成立都保留原结果，不会因为第二意见把任务卡住：

| 情况 | 行为 | 面板上 |
|---|---|---|
| MCode 结果通过校验和独立复核 | 采用 MCode 的结果，`supervisor.escalation.status` 记为 `replaced` | MCode 重分析：完成 |
| MCode 输出不合协议或没过校验 | 保留原结果，记为 `rejected_output`，没过的是哪几条写在 `reason` | MCode 重分析：未采纳 |
| 独立复核不认可 MCode 的结果 | 保留原结果，记为 `review_rejected`，复核意见在 `supervisor.escalation.review` | MCode 重分析：未采纳 |
| 复核本身没能运行 | 保留原结果，记为 `review_unavailable`：没人看过的结论，不顶替一个被看过的 | MCode 重分析：未采纳 |
| MCode 找不到、没有登录态、超时、退出码非 0 | 保留原结果，记为 `failed`，原因写失败代码 | MCode 重分析：未采纳 |
| 复核被关掉，或裁决里没有 `confidence` | 不介入 | 未开启 |

采用之后，随结果发布的复核结论（`supervisor.confidence` 等）描述的是**被采用的那份**，也就是 MCode 的
重分析；复核员对第一轮结果的意见留在 `supervisor.escalation.original_review`。

`supervisor.escalation` 还会带 `original_analysis` / `reanalysis`（各自从两轮报告里提取的分类和根因短摘）
和 `root_cause_agrees`：两轮写出的根因字面上是否一致。没走到替换那一步时不写这几个字段。

配置都在 `$HLJ_HOME/.env`：

| 变量 | 默认 | 说明 |
|---|---|---|
| `HLJ_ESCALATION_CONFIDENCE_THRESHOLD` | `0.7` | 低于它才介入；`0` 关闭 |
| `HLJ_MCODE_ESCALATION` | `auto` | `auto` 只在找得到 MCode CLI 时介入；`on` 找不到也尝试；`off` 关闭 |
| `HLJ_MCODE_BIN` | 空 | MCode CLI 路径，留空用 PATH 里的 `mcode` |
| `HLJ_MCODE_DATA_DIR` | 空 | MCode 数据目录（登录态），留空用 `~/.minimax` |
| `HLJ_MCODE_PERMISSION` | `smart` | 传给 `mcode exec --permission`：`smart` / `full` / `off` |
| `HLJ_MCODE_TIMEOUT` | `1800` | 单次重分析超时（秒） |

前提是跑面板的那台机器上装了 MCode CLI 并登录过（`mcode login`）。MCode 和 ZCode/Codex 一样跑在
隔离的 HOME 里：它的登录态通过 `MINIMAX_DATA_DIR` 指过去，真实的家目录（密钥、`$HLJ_HOME` 的 `.env`、各个
会话库）不在它能碰到的范围里。给它的环境只有路径、语言、代理和日志查询密钥（同 ZCode，只在内存里传递，
供它自己查一轮日志）。`./doctor.sh` 不检查 MCode，没装时 `auto` 模式只是不介入。

## 问题进来之后怎么走

面板不判断一个问题是不是故障、使用咨询还是需求。这个判断以前由模型先做一次，测下来只有六成准，被误判成"使用咨询"的问题连日志都不会去查。现在：

- **原样交给 Worker**，请求里带上提问时间。类别由 Worker 查过日志和代码之后在报告里给出。
- **不反问**。以前会先问订单号、再问时间；122 条真实反馈里 122 条都会被问，而带了订单号的 9 条正确率反而低于没带的（3/9 对 65/108）。顾问的话里没有时间和单号时，Worker 用提问时间当锚点，在那个时间段里找报错。
- **任务类型只认人选的**：输入框里的「类型」，或者问题开头的方括号前缀（`[咨询]` `[排障]` `[需求]`），不靠关键词猜。一句话里一个故障词都没有（"上班以后帮我弄到已推荐一下"）也照样排查。
- 想只要使用说明、不查日志，选「使用咨询」或在开头写 `[咨询]`；只要需求分析选「需求分析」或写 `[需求]`。
- **追问**接着原会话继续查。它需要任务已经结束、且留着可恢复的分析会话；追问会覆盖任务记录里上一轮的结论文字，过程播报还在。

## 本机耦合是怎么处理的

仓库里**不提交**任何 `/Users/<user>/...`、用户专属安装路径、固定中转站 IP 或密钥。
所有机器相关值在 `install.sh` 运行时探测并写入 `$HLJ_HOME`，明细见 [docs/PORTABILITY.md](docs/PORTABILITY.md)。

`tests/test_portability.py` 会扫描仓库，出现以下内容即失败：

- `/Users/<name>`、未许可的 `/Applications/<app>`、`/opt/homebrew/...`
- 固定公网 IP（如旧中转站地址）
- 硬编码密钥
- 代码文件里再出现聊天框架或企业微信的名字

## 常见问题

**输入框上面写着「引擎未就绪」？**
按提示做：通常是还没跑 `./install.sh`，或者 ZCode 没装又没有可用的 Codex。`./doctor.sh` 列出每一项。
引擎没就绪时任务仍然可以建，但 Worker 会以失败结束。

**任务显示「进程已离线」？**
Worker 进程没了（机器重启、被杀），任务停在原地。面板上可以「重新启动」或「停止」。

**追问按钮不见了？**
只有已结束、且留着分析会话的任务能追问。运行中的任务要等它结束。

**怎么确认切换真的发生了？**
Worker 任务目录里看 `provider-fallback.json`（从哪条线切到哪条）和 `provider-route.json`
（最终产出结果的线路）。面板的任务对话里也会出现“自动切换备用线路”的播报。

**ZCode 报 `write EPIPE`？**
指向中转站故障：服务端在接收大请求体时断开，不是 ZCode 自身崩溃。用 `curl` 直接打
`$HLJ_RELAY_BASE_URL/chat/completions` 复现，再查中转站进程和上游 key。

**9120 端口被占用？**
旧的面板可能还在跑。`HLJ_PANEL_PORT=9121 ./start.sh`，或先停掉旧进程。`./status.sh` 会读取 `.env` 里的端口。

**没有代码快照会怎样？**
Worker 仍可基于 SLS 日志给出结论，但会明确标注"代码证据缺失"。把仓库快照放到
`$HLJ_HOME/repos` 或设置 `HLJ_REPO_ROOT` 即可。

**想把结论推回群里？**
这一轮没有接。面板建的任务不带收件群，Worker 的推送逻辑不会触发。

## 安全

- `.env`、任务库、`worker-home`、`codex-home`、`zcode-data`、上传的截图权限均为 `600/700`，且被 `.gitignore` 排除。
- 面板只绑 `127.0.0.1`；写接口必须带面板页面自己的请求头且同源，别的网页打不到它。
- Worker 子进程只继承白名单环境变量（`GLM_API_KEY`、`HLJ_HPLUS_*`，以及只在内存里传递的日志查询密钥 `AGENT_SCOPE_SLS_API_KEY` 和数仓只读账号 `HLJ_DWS_*`，供 Worker 自查日志和查表用），不会拿到整份环境。
- 日志与报告在落盘前会脱敏手机号、身份证、token。
- 面板只接收在输入框里提交的问题。Worker 不截屏、不调用 osascript，也不读任何聊天软件的窗口。
- 提交前请运行 `./scripts/audit-local-refs.sh` 和 `python3 -m unittest discover -s tests`。

## 发布注意

仓库里有公司接口域名、表名和排障方法。客户身份信息已经移出或打码，是否公开请按公司规定判断。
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

MIT，见 [LICENSE](LICENSE)。`skills/technical-writing` 保留其原始 LICENSE（MIT，RainbowBird）。

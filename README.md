# hermes-hlj

企业微信排障机器人：**Hermes 负责收发消息，ZCode / Codex 作为后台 Worker 排查**。
仓库里是消息入口插件、Worker、技能和配置模板；clone 到一台新机器后跑三个脚本即可启动。

> 不是安装包，也不是 Docker 镜像。就是普通的 GitHub 项目：`git clone` → `./install.sh` → `./start.sh`。

## 它做什么

```
企业微信消息
   │  WebSocket 长连接（出站，无需公网端口）
   ▼
Hermes Gateway ── 入口：只挡明确不是问题的消息（寒暄、表情、确认收到）
   │  其余原样交给 Worker，不先判断是故障、规则还是需求
   │  team_dispatch（带上反馈时间和提问人）
   ▼
隔离 Worker（ZCode 优先，缺失时回退 Codex）
   ├─ 抓线索 → 只读 SLS 日志（经 AgentScope 网关）→ 查当天发版/重启时间线 → 追调用链
   ├─ 只读代码快照检索
   ├─ 报告里给类别、原因、位置和 0～1 的置信度（类别由 Worker 查过之后定）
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
| `HLJ_DWS_HOST` / `HLJ_DWS_PORT` / `HLJ_DWS_USER` / `HLJ_DWS_PASSWORD` | 否 | 数仓只读账号，Worker 查库里的副本数据用，见[数仓查表](#数仓查表) |
| `HLJ_FEEDBACK_WEBHOOK_URL` / `HLJ_DEEP_WEBHOOK_URL` | 否 | 反馈群/研发群群机器人 |
| `HLJ_WORKER_DASHBOARD_PORT` | 否 | 默认 `9120` |

## 日志查询密钥

AgentScope 网关从 2026-11-24 起校验一把团队共享的查询密钥，仓库里不带它。每台机器导入一次（交互式输入，不进 shell 历史）：

```bash
python3 plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py import
```

密钥落在 `~/.config/hlj-ai-agents/agent-scope-sls-key`（目录 700、文件 600）；也可以改用环境变量 `AGENT_SCOPE_SLS_API_KEY`。
`./doctor.sh` 会检查它。没有密钥时查询一律 `401 SLS_QUERY_UNAUTHORIZED`，任务以 `SLS_QUERY_FAILED` 结束。

## 数仓查表

Worker 可以用 `skills/hlj-db-query` 查业务库在数仓里的**副本**（`emr_dlf.hlj_ods.*`），用来核对某个客户、订单、单据在库里的状态、归属和记录。副本每天凌晨同步一次：**当天发生的数据看不到**，所以它补的是日志之外的"库里当时是什么样"，实时的客资仍在 H+ 查询那一侧。

- 账号用数仓的只读账号，写进 `$HERMES_HOME/.env` 的 `HLJ_DWS_HOST` / `HLJ_DWS_PORT` / `HLJ_DWS_USER` / `HLJ_DWS_PASSWORD`；主机、用户、密码三项齐全才启用，缺任何一项查表工具都报"未配置"。账号本身对业务数据只有查询权限。
- 密码和日志查询密钥走同一条路：只在内存里传给 Worker 子进程，不进仓库、日志和报告。
- 脚本自己再拦一层：只放行单条 `SELECT`（或 `WITH … SELECT`），只能查 `emr_dlf` 下的副本表，每次最多 200 行、30 秒，每个任务最多 25 次；输出里的手机号、身份证、令牌已打码。
- 每次结果开头带所用表的"数据截至"时间。**数仓里查不到，不等于没有入库**，可能只是还没同步。
- 本机 `python3` 需要装了 `pymysql`。

用法见 [skills/hlj-db-query/SKILL.md](plugins/hlj-team/skills/hlj-db-query/SKILL.md)。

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

## 结果发出去之前的两道检查

Worker 的结论在发给任何群之前依次过两道关，都在 worker 里完成：

1. **运行时规则**：两段式输出、长度上限、按任务类型必须有的要素。排障报告要有线索、类别（四选一）、当天故障时间线、反证清单、根因或假设、影响、建议，以及单独一行的置信度（0 到 1 的小数，只校验格式和范围，不按数值做任何事）。不能有"任务未完成"这类占位话。
2. **标识符核对**：报告里引用的订单号、traceId、userId 必须能在本次任务拿到的日志、请求和代码资料里找到，防止编造。

同一条规则还拦两样东西，用的是固定规则而不是模型：

- **泄密**：报告里出现密钥、登录令牌、完整手机号或身份证号。判法就是脱敏本身——脱敏会改写的内容一律算泄密，所以两边永远不会口径不一。
- **危险建议**：让顾问直接改库、删数据、在线上执行写操作。这类建议改成交给研发处理。

没通过时把修改要求交回同一个会话修，最多 2 轮；仍不过，任务判失败，只发失败通知。
复核不过的第一轮，会先让同一个会话写一段不超过 150 字的反思（哪些结论缺证据、修正前先核实什么），修复要求连同这段反思一起发回；反思存在 `workdir/reflection.json`，`verification-attempts.json` 里也留了记录。

### 独立复核（默认关闭）

还有第三道可选的关：一个没参与分析的新会话，只拿到原始问题、证据和这份结果再审一遍。**默认关闭**，因为它没有在真实任务上跑过，也没有证据表明它拦下过错；泄密和危险建议已经由上面的固定规则负责。打开后每次任务要多花一轮模型调用。

| 配置 | 作用 |
|---|---|
| `supervisor_max_rounds` | 默认 `0`（关闭）。填 `1` 打开：复核不过时回原会话修 1 轮，仍不过就不当结论发布 |
| `supervisor_strictness` | `lenient`（默认）只在结论与证据矛盾、答非所问、泄密、危险建议时报不过，并可把反馈群摘要改通顺（改写稿要重新过前两道检查才采用）；`strict` 按全部标准判，不改写 |

改模板里的值，再跑一次 `./install.sh`，`config.yaml` 会随之重新生成。打开后看 `verification-attempts.json` 和 `final-result.json` 里的复核记录，再决定要不要换成 `strict`。

Worker 结束时会在输出末尾打一行任务回执。入口认出这是完成通知后，直接把任务库里已校验的摘要原样回复，不再让模型重新组织语言。

## 复核置信度低时：MCode 独立重分析

复核员的裁决里带一个 `confidence`（0 到 1）。低于阈值时，Worker 在发布前把这次任务交给 MiniMax MCode
做一次**独立重分析**：新开一个无头会话（`mcode exec`），只给原始请求、日志和代码证据，不给上一轮结论。
MCode 的结果要过和第一轮一样的两道关——运行时规则和标识符核对，再加一次独立复核——才会顶替原结果。

**它看不到上一轮写了什么。** 重分析不在任务目录里跑：Worker 另建一个私有目录，只放第一轮开始时就有的
输入（`request.json`、日志和 H+ 查询结果、技能、附件截图）；任务目录里第一轮留下的东西一样都不带
（修复过一轮的话，`verification-attempts.json` 里就存着上一轮的结论）。跑完，这个目录连同 MCode 写进去的
东西一起删除。

任何一步不成立都保留原结果，不会因为第二意见把任务卡住：

| 情况 | 行为 |
|---|---|
| MCode 结果通过校验和独立复核 | 采用 MCode 的结果，`supervisor.escalation.status` 记为 `replaced` |
| MCode 输出不合协议或没过校验 | 保留原结果，记为 `rejected_output`，没过的是哪几条写在 `reason` |
| 独立复核不认可 MCode 的结果 | 保留原结果，记为 `review_rejected`，复核意见在 `supervisor.escalation.review` |
| 复核本身没能运行 | 保留原结果，记为 `review_unavailable`：没人看过的结论，不顶替一个被看过的 |
| MCode 找不到、没有登录态、超时、退出码非 0 | 保留原结果，记为 `failed`，原因写失败代码 |
| 复核被关掉，或裁决里没有 `confidence` | 不介入 |

采用之后，随结果发布的复核结论（`supervisor.confidence` 等）描述的是**被采用的那份**，也就是 MCode 的
重分析；复核员对第一轮结果的意见留在 `supervisor.escalation.original_review`。

`supervisor.escalation` 还会带 `original_analysis` / `reanalysis`（各自从两轮报告里提取的分类和根因短摘）
和 `root_cause_agrees`：两轮写出的根因字面上是否一致。没走到替换那一步时不写这几个字段。

配置都在 `$HERMES_HOME/.env`：

| 变量 | 默认 | 说明 |
|---|---|---|
| `HLJ_ESCALATION_CONFIDENCE_THRESHOLD` | `0.7` | 低于它才介入；`0` 关闭 |
| `HLJ_MCODE_ESCALATION` | `auto` | `auto` 只在找得到 MCode CLI 时介入；`on` 找不到也尝试；`off` 关闭 |
| `HLJ_MCODE_BIN` | 空 | MCode CLI 路径，留空用 PATH 里的 `mcode` |
| `HLJ_MCODE_DATA_DIR` | 空 | MCode 数据目录（登录态），留空用 `~/.minimax` |
| `HLJ_MCODE_PERMISSION` | `smart` | 传给 `mcode exec --permission`：`smart` / `full` / `off` |
| `HLJ_MCODE_TIMEOUT` | `1800` | 单次重分析超时（秒） |

前提是跑 Hermes 的那台机器上装了 MCode CLI 并登录过（`mcode login`）。MCode 和 ZCode/Codex 一样跑在
隔离的 HOME 里：它的登录态通过 `MINIMAX_DATA_DIR` 指过去，真实的家目录（密钥、Hermes 的 `.env`、各个
会话库）不在它能碰到的范围里。给它的环境只有路径、语言、代理和日志查询密钥（同 ZCode，只在内存里传递，
供它自己查一轮日志）。`./doctor.sh` 不检查 MCode，没装时 `auto` 模式只是不介入。

## 消息进来之后怎么走
入口不判断一条消息是故障、使用咨询还是需求。这个判断以前由模型先做一次，测下来只有六成准，被误判成"使用咨询"的问题连日志都不会去查。现在：

- **只有明确不是在说问题的消息才不派单**（寒暄、表情、确认收到、致谢），问已有任务的进展走 `team_task`。
- **其余原样交给 Worker**，请求里带上反馈时间（派单时刻）和提问人。类别由 Worker 查过日志和代码之后在报告里给出。
- **不反问**。以前会先问订单号、再问时间；122 条真实反馈里 122 条都会被问，而带了订单号的 9 条正确率反而低于没带的（3/9 对 65/108）。顾问的话里没有时间和单号时，Worker 用反馈时间当锚点，在那个时间段里找报错。
- **任务类型只认人写的方括号前缀**（`[咨询]` `[排障]` `[需求]`），不靠关键词猜。一句话里一个故障词都没有（"上班以后帮我弄到已推荐一下"）也照样排查。
- 想只要使用说明、不查日志，在消息开头写 `[咨询]`；只要需求分析写 `[需求]`。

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
- Worker 子进程只继承白名单环境变量（`GLM_API_KEY`、`HLJ_HPLUS_*`，以及只在内存里传递的日志查询密钥 `AGENT_SCOPE_SLS_API_KEY` 和数仓只读账号 `HLJ_DWS_*`，供 Worker 自查日志和查表用），不会拿到整份环境。
- 日志与报告在落盘前会脱敏手机号、身份证、token。
- 反馈群的消息只从无影云手机抓取。Worker 不截屏、不调用 osascript，也不读桌面版企业微信的窗口。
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

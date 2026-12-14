# 运行前准备

`git clone` 只带走代码。一台机器要跑起 hermes-hlj，下面三类东西都得另外具备：

1. **软件**：机器上要装好的程序。
2. **配置**：每台机器要填一次的密钥和地址，都不在仓库里。
3. **网络**：机器要能主动访问到的地址。

装完之后 `./doctor.sh` 会检查其中大部分项目。哪一项没过，回到本文对应的小节。

## 一张表看完

| 类别 | 需要什么 | 必需吗 | 具体要求 | 检查 |
|---|---|---|---|---|
| 软件 | 操作系统 | 是 | macOS 是主要目标。Linux 只验证过安装脚本、自检和单测，而且只能用 Codex 引擎 | `uname -s` |
| 软件 | `git` | 是 | clone 本仓库 | `git --version` |
| 软件 | `python3` | 是 | 3.9 及以上，只用标准库。跑安装、体检、面板、启动器和 Worker | `python3 --version` |
| 软件 | ZCode.app | 用 ZCode 引擎时（推荐） | macOS 应用，安装器从 `/Applications/ZCode.app` 探测 | `ls /Applications/ZCode.app` |
| 软件 | Node.js | 用 ZCode 引擎时 | 22.13 及以上，ZCode 命令行用到了 `node:sqlite`。安装器会挑第一个能启动 ZCode 的那个 | `./doctor.sh` |
| 软件 | Codex CLI | 没有 ZCode 时 | `codex` 在 PATH 里，或 ChatGPT.app 自带的那份 | `codex --version` |
| 配置 | `.env` | 视引擎而定 | 填了中转站就要填 `HLJ_RELAY_BASE_URL` 和 `GLM_API_KEY`；两项留空时，ZCode 引擎直接用桌面版 ZCode 的模型设置 | `./doctor.sh` |
| 配置 | AgentScope 查询密钥 | 排障必需 | 团队共用的一把密钥，每台机器导入一次 | `./doctor.sh` |
| 网络 | 出站访问 | 是 | 模型服务（中转站，或桌面版 ZCode 所用的那家）、AgentScope 网关 | 见[网络](#网络) |

## git

macOS 自带。没有的话运行 `xcode-select --install`，或者 `brew install git`。
Debian / Ubuntu：`sudo apt-get install -y git`。

## python3

- 要求 3.9 及以上。macOS 系统自带的是 3.9.6，够用。
- 用到它的是本仓库自己的全部代码：`install.sh`、`start.sh`、`doctor.sh`、`status.sh`，面板、启动器、
  Worker，以及导入查询密钥的脚本。都只用标准库；数仓查表另外需要 `pymysql`。
- 缺了或者版本太低时，`install.sh` 报 `python3 3.9+ is required`，然后退出。

## Worker 引擎

安装时按下面的顺序探测，用第一个可用的：

1. `.env` 或环境变量里的 `HLJ_ZCODE_BIN` 和 `HLJ_ZCODE_NODE_BIN`
2. `/Applications/ZCode.app/Contents/Resources/glm/zcode.cjs`，加上第一个能启动它的 Node
3. `HLJ_CODEX_BIN`，或 PATH 里的 `codex`，或 ChatGPT.app 自带的那份

- **ZCode** 只有 macOS 版，是当前生产使用的引擎。
- **Node** 要求 22.13 及以上：ZCode 命令行用到了 `node:sqlite` 这个内置模块，Node 20 下它一启动就退出
  （实测 26.12 可用、20.20 不行）。安装器不会只看 `node --version`，而是拿每个候选 Node 去启动一次 ZCode，
  用第一个成功的。候选顺序是环境变量、PATH 里的 `node`、`~/.local/share/zcode-node`、`/usr/local`、
  `/opt/homebrew` 下的 `node-*/bin/node`。
- **Codex** 用 `npm i -g @openai/codex` 安装。`.env` 里的 `HLJ_RELAY_WIRE_API` 决定它走 `chat` 还是 `responses`；
  Codex 0.158 起只支持 `/v1/responses`，中转站只有 `chat/completions` 时请用 ZCode。

**模型设置**跟着 `.env`：

- 填了中转站（`HLJ_RELAY_BASE_URL` + `GLM_API_KEY`）：安装器生成 `$HLJ_HOME/hlj-team/zcode-data/provider_config.json`，
  指向中转站。
- 两项留空：安装器把桌面版 ZCode 的模型设置复制一份到同一个位置，只留一个提供商、默认模型和思考档位。
  这份文件带着那个提供商的 key，权限 600，只留在本机。复制用的源文件默认是 `~/.zcode/v2/provider_config.json`，
  可以用环境变量 `ZCODE_PROVIDER_SOURCE` 换成别的；留哪个提供商由 `HLJ_ZCODE_PROVIDER_ID` 决定，默认 `bigmodel-api`。

已有的模型设置不会被覆盖；改了 `.env` 里的中转站或模型后，跑 `./install.sh --force` 重新生成。

一个引擎都没找到时，安装结束时打印 `[engine] none: neither ZCode nor Codex was detected, so the Worker cannot run`，
`./doctor.sh` 报 `FAIL worker engine`，面板的输入框上方提示「引擎未就绪」。

## MCode CLI（可选）

复核置信度低于阈值时，Worker 会调用 MCode 做一次独立重分析（见 [docs/PIPELINE.md](PIPELINE.md) 的「复核置信度低时：MCode 独立重分析」）。不装也能跑：
默认的 `HLJ_MCODE_ESCALATION=auto` 只在找得到 `mcode` 时才介入。

- 在这台机器上装好 MiniMax Code CLI，并执行一次 `mcode login`。登录态保存在 MCode 自己的数据目录
  （默认 `~/.minimax`，可用 `HLJ_MCODE_DATA_DIR` 指向别处）。
- `mcode` 不在 PATH 里时，用 `HLJ_MCODE_BIN` 指向可执行文件。
- MCode 和 ZCode/Codex 一样跑在 Worker 的隔离 HOME 里：登录态通过 `MINIMAX_DATA_DIR` 指向它自己的
  数据目录，所以这个目录必须在（装好并登录过）。找不到时升级不介入，原因记为 `MCODE_DATA_DIR_MISSING`。
- 重分析在另一个只放了输入的私有目录里跑，不碰任务目录里第一轮留下的东西。
- `./doctor.sh` 不检查 MCode。

## 网络

全部是出站访问，不需要公网 IP，也不用开放入站端口。面板只监听本机的 `127.0.0.1:9120`。

| 地址 | 用途 | 什么时候需要 |
|---|---|---|
| `.env` 里的 `HLJ_RELAY_BASE_URL` | 模型中转站，Worker 走它 | 配置了中转站时 |
| 桌面版 ZCode 所用的模型服务 | ZCode 引擎的模型调用 | 没配中转站时 |
| `https://dev-api.hunliji.com` | AgentScope 网关，查日志 | 排障时 |
| `https://api.deepseek.com` | 备用线路 | 配了 `DEEPSEEK_API_KEY` 时 |
| `https://admin.hunliji.com` | H+ 客资查询 | 配了 cookie 或 token 时 |
| `HLJ_TRIAGE_BASE_URL` 及各 provider 的端点 | 三模型定位，见 [TRIAGE.md](TRIAGE.md) | 配了对应密钥时 |

安装本身不下载任何东西。

## `.env`

位置是 `$HLJ_HOME/.env`（默认 `~/.hlj/.env`）。还没有这个文件时，`./install.sh` 从 `.env.example` 复制一份。
已经有了的时候，它只把本仓库缺的变量连注释追加到末尾，已有的行一个字不动。权限保持 600。
改完再跑一次 `./install.sh`，它会据此生成 Worker 引擎的配置。

没有一律必填的值：

| 变量 | 说明 |
|---|---|
| `HLJ_RELAY_BASE_URL` / `GLM_API_KEY` | OpenAI 兼容中转站（结尾必须是 `/v1`）和 key。留空时 ZCode 引擎用桌面版 ZCode 的模型设置；Codex 引擎必须填 |

可选的包括备用线路的 `DEEPSEEK_API_KEY`、模型名、超时、H+ 的 cookie 和 token、数仓只读账号、独立复核、
MCode 重分析、三模型定位、面板端口。完整列表以 [.env.example](../.env.example) 为准。

`.env` 里同一个变量写了两遍时，以先出现的那一行为准（Worker 和启动器都这么读）。

## AgentScope 查询密钥

AgentScope 网关会校验一把团队共用的查询密钥，仓库里不带它。每台机器导入一次：

```bash
python3 plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py import
```

密钥落在 `~/.config/hlj-ai-agents/agent-scope-sls-key`，也可以改用环境变量 `AGENT_SCOPE_SLS_API_KEY`。
Worker 在隔离的环境里查询日志，读不到 `~/.config`，所以它先用自己真实的 HOME 读出密钥，再只在内存里传给查询脚本；
这一步是自动的，不需要额外配置。
说明见 README 的[日志查询密钥](../README.md#日志查询密钥)。

## 可选的准备

- **代码快照**：把各仓库的只读快照放进 `$HLJ_HOME/repos`，或者用 `HLJ_REPO_ROOT` 指向一个目录。
  没有时 Worker 只依据日志下结论，并标注"代码证据缺失"。
- **数仓只读账号**：`HLJ_DWS_HOST` / `HLJ_DWS_PORT` / `HLJ_DWS_USER` / `HLJ_DWS_PASSWORD` 四项齐全才启用，见 README 的数仓查表。

## 从旧目录迁过来

Hermes 时期的目录（如 `~/.hermes-hlj`）里有 `.env` 的值和任务历史：

```bash
./install.sh --adopt-from ~/.hermes-hlj
```

只动本仓库的 `.env.example` 用得到的键：新 `.env` 里还空着或仍是模板默认值的，换成旧目录的值，手改过的保持不变；
并把任务库和任务目录复制过来。旧目录只读，原样不动。迁来的值填在模板里对应的那一行，不是追加在文件末尾。

## 新机器的最短路径

```bash
git clone <仓库地址> hermes-hlj
cd hermes-hlj
./install.sh                 # 探测路径和引擎，写入 ~/.hlj
$EDITOR ~/.hlj/.env          # 需要的密钥
./install.sh                 # 再跑一次，生成 Worker 引擎配置
python3 plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py import
./doctor.sh
./start.sh
```

想装到别的目录，每一步都带上 `HLJ_HOME=<目录>`。

想先看安装会做什么：`python3 scripts/setup_home.py --home <目录> --dry-run`。它不写任何文件，也不启动任何模型。

## 缺东西时是什么样

| 看到什么 | 缺的是 | 怎么办 |
|---|---|---|
| `git: command not found` | git | 见[git](#git) |
| `python3 3.9+ is required` | 没有 python3，或版本太低 | 见[python3](#python3) |
| doctor 的 `FAIL .env`、`FAIL install manifest` | 还没跑过 `./install.sh` | 跑一次 `./install.sh` |
| doctor 的 `FAIL ZCode CLI`，或 worker 报 `ZCODE_EXIT_NONZERO` 且日志里有 `No such built-in module: node:sqlite` | Node 太旧，ZCode 命令行启动不了 | 重跑 `./install.sh`，它会换一个能用的 Node；都没有就先装 Node 22.13 或更新 |
| worker 报 `ZCODE_MODEL_NOT_SELECTED` | Worker 的模型配置还没生成 | 重跑 `./install.sh`：留空中转站时它复制桌面版 ZCode 的模型设置；用中转站时先填好 `HLJ_RELAY_BASE_URL` 和 `GLM_API_KEY` |
| worker 报 `ZCODE_NOT_FOUND` 或 `CODEX_NOT_FOUND` | 引擎的命令行找不到 | 见[Worker 引擎](#worker-引擎) |
| `[engine] none: neither ZCode nor Codex was detected, so the Worker cannot run`，doctor 的 `FAIL worker engine`，或面板输入框上方的「引擎未就绪」 | 没有可用的 Worker 引擎 | 见[Worker 引擎](#worker-引擎) |
| doctor 的 `WARN env DEEPSEEK_API_KEY` | 备用线路没配，主线路故障时任务直接失败 | 在 `.env` 里填 `DEEPSEEK_API_KEY` |
| doctor 的 `FAIL relay tcp` | 中转站不通 | 查中转站；或留空中转站，改用桌面版 ZCode 的模型设置后 `./install.sh --force` |
| doctor 的 `FAIL AgentScope query key` | 没导入查询密钥 | 见[AgentScope 查询密钥](#agentscope-查询密钥) |
| 查询返回 `401 SLS_QUERY_UNAUTHORIZED` | 没有密钥，或查询脚本还是旧版 | 先导入密钥；再确认 `plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py` 存在 |
| `cannot listen on http://127.0.0.1:9120` | 面板的端口被占用 | 换一个 `HLJ_PANEL_PORT` |
| 面板上任务标着「进程已离线」 | Worker 进程没了（重启、被杀） | 在面板上「重新启动」或「停止」 |

## 这份清单验证到什么程度

2026-12-14，拆掉聊天框架之后：

- **已验证**：面板、启动器、任务库和 Worker 的起停在本机用桩 Worker 端到端跑通——从面板的接口建任务、起进程、
  出结论、追问、停止，不调模型；全量单测在 Python 3.13 上通过。
- **未验证**：还没有一条真实问题在这条路上从头跑到尾。第一次真实运行就是它的首测。
  Linux 上 Worker 的运行；Codex 引擎在面板这条路上的运行；独立复核和 MCode 重分析在面板任务上的触发。
- 2026-11-27（Hermes 时期）：导入查询密钥后 SLS 查询返回 200；单测在 Python 3.9、3.12、3.13、3.14 上通过；
  Linux 容器（断网）里安装脚本、预检、单测通过。

# 运行前准备

`git clone` 只带走代码。一台机器要跑起 hermes-hlj，下面三类东西都得另外具备：

1. **软件**：机器上要装好的程序。
2. **配置**：每台机器要填一次的密钥和地址，都不在仓库里。
3. **网络**：机器要能主动访问到的地址。

装完之后 `./doctor.sh` 会检查其中大部分项目。哪一项没过，回到本文对应的小节。

## 一张表看完

| 类别 | 需要什么 | 必需吗 | 具体要求 | 检查 |
|---|---|---|---|---|
| 软件 | 操作系统 | 是 | macOS 是主要目标，已在真机上验证。Linux 只验证过安装脚本和自检，gateway 与 Worker 没验证，而且只能用 Codex 引擎 | `uname -s` |
| 软件 | `git` | 是 | clone 本仓库；Hermes 官方安装器也要用 | `git --version` |
| 软件 | `curl` | 是 | `install.sh` 和 Hermes 官方安装器都用它下载 | `curl --version` |
| 软件 | `python3` | 是 | 3.9 及以上。只用来跑本仓库的安装、启动、预检脚本 | `python3 --version` |
| 软件 | Hermes Agent | 是 | 没装时 `./install.sh` 会调用官方安装器，它自己会准备好 Python 3.14 和 Node | `command -v hermes` |
| 软件 | ZCode.app | 用 ZCode 引擎时（推荐） | macOS 应用，安装器从 `/Applications/ZCode.app` 探测 | `ls /Applications/ZCode.app` |
| 软件 | Node.js | 用 ZCode 引擎时 | 22.13 及以上，ZCode 命令行用到了 `node:sqlite`。安装器会挑第一个能启动 ZCode 的那个，通常是 Hermes 自带的 | `./doctor.sh` |
| 软件 | Codex CLI | 没有 ZCode 时 | `codex` 在 PATH 里，或 ChatGPT.app 自带的那份 | `codex --version` |
| 软件 | 磁盘空间 | 是 | Hermes 本体约 2.6GB，每个 profile 首次运行再加 0.4–0.7GB，建议预留 5GB 以上 | `df -h ~` |
| 配置 | `.env` 的 4 个必填值 | 是 | 中转站地址、中转站 key、企业微信 Bot ID 和 Secret | `./doctor.sh` |
| 配置 | AgentScope 查询密钥 | 排障必需 | 团队共用的一把密钥，每台机器导入一次 | `./doctor.sh` |
| 配置 | 花名名单和企微 ID | 是 | `config/private/` 下的两个文件，仓库只带示例值 | `./doctor.sh` |
| 网络 | 出站访问 | 是 | 中转站、AgentScope 网关、企业微信；装 Hermes 时还要 GitHub 和包源 | 见[网络](#网络) |

## git 和 curl

macOS 自带。没有的话运行 `xcode-select --install`，或者 `brew install git curl`。
Debian / Ubuntu：`sudo apt-get install -y git curl`。

机器上没有 Hermes 时，`install.sh` 会先检查这两个命令，缺哪个就报
`git is required to bootstrap hermes` 或 `curl is required to bootstrap hermes`，然后退出。

## python3

- 要求 3.9 及以上。macOS 系统自带的是 3.9.6，够用。3.9、3.12、3.13、3.14 都跑过全部单测。
- 用到它的是本仓库自己的脚本：`install.sh`、`start.sh`、`doctor.sh`、`dashboard.sh`、`status.sh`、
  `stop.sh`、`bin/hlj-hermes`，以及导入查询密钥的脚本。
- Hermes 的运行时是另一份 Python。官方安装器按它自己锁定的版本（当前是 3.14）通过 uv 获取，
  机器上没有就下载，不用手动装。

缺了或者版本太低时，`install.sh` 报 `python3 3.9+ is required`，然后退出。

## Hermes Agent

不需要手动装。PATH 里没有 `hermes`、`~/.local/bin/hermes` 也不存在时，`install.sh` 会执行官方安装器。

官方安装器会做这些事（2026-11-27 在一台模拟的新电脑上完整跑过一遍，19 分钟、3.4GB）：

- 要求 `git` 和 `curl` 能用。macOS 上如果 git 只是系统的占位版本，它会触发 `xcode-select --install`
- 从 GitHub 下载 uv、clone Hermes 源码；机器上没有 Python 3.14 时再下载
- 装到 `~/.hermes/hermes-agent`，把 `hermes` 放到 `~/.local/bin`，并在 shell 配置里把这个目录加进 PATH
- 支持 `--non-interactive`，跳过需要输入的步骤

想自己先把 Hermes 装好也可以，装完后 `install.sh` 会找到它。想跳过这一步，用 `./install.sh --skip-hermes`。

## Worker 引擎

安装时按下面的顺序探测，用第一个可用的：

1. 环境变量 `HLJ_ZCODE_BIN` 和 `HLJ_ZCODE_NODE_BIN`
2. `/Applications/ZCode.app/Contents/Resources/glm/zcode.cjs`，加上 PATH 里的 `node`
3. 环境变量 `HLJ_CODEX_BIN`，或 PATH 里的 `codex`

- **ZCode** 只有 macOS 版，是当前生产使用的引擎。
- **Node** 要求 22.13 及以上：ZCode 命令行用到了 `node:sqlite` 这个内置模块，Node 20 下它一启动就退出
  （实测 26.12 可用、20.20 不行）。安装器不会只看 `node --version`，而是拿每个候选 Node 去启动一次 ZCode，
  用第一个成功的。候选顺序是环境变量、PATH 里的 `node`、`~/.hermes/tools/node-*/bin/node`、Homebrew 目录。
  Hermes 官方安装器会在 `~/.hermes/tools` 放一份够新的 Node，所以装完 Hermes 通常已经有了。
- **Codex** 用 `npm i -g @openai/codex` 安装。`.env` 里的 `HLJ_RELAY_WIRE_API` 决定它走 `chat` 还是 `responses`；
  README 提醒 0.158 起的 Codex 只支持 `/v1/responses`，中转站只有 `chat/completions` 时请用 ZCode。

一个都没找到时，安装结束时打印 `[engine] none: neither ZCode nor Codex was detected`，
`./doctor.sh` 报 `FAIL worker engine`。

## MCode CLI（可选）

复核置信度低于阈值时，Worker 会调用 MCode 做一次独立重分析（见 README 的对应一节）。不装也能跑：
默认的 `HLJ_MCODE_ESCALATION=auto` 只在找得到 `mcode` 时才介入。

- 在这台机器上装好 MiniMax Code CLI，并执行一次 `mcode login`。登录态保存在 MCode 自己的数据目录
  （默认 `~/.minimax`，可用 `HLJ_MCODE_DATA_DIR` 指向别处）。
- `mcode` 不在 PATH 里时，用 `HLJ_MCODE_BIN` 指向可执行文件。
- MCode 要读自己的登录态，所以它不继承 Worker 的隔离 HOME，只继承 PATH、语言和代理设置；
  工作目录仍然是任务沙箱。
- `./doctor.sh` 不检查 MCode。

## 磁盘

本机实测：`~/.hermes` 下 `hermes-agent` 1.0GB、`tools` 0.9GB、`installs` 0.4GB、`cache` 0.3GB。
hermes-hlj 装进一个全新的 profile 后，Hermes 首次运行还要在里面铺 0.4–0.7GB 的运行环境，之后不再重复。

## 网络

全部是出站访问，不需要公网 IP，也不用开放入站端口。任务面板只监听本机的 `127.0.0.1:9120`。

| 地址 | 用途 | 什么时候需要 |
|---|---|---|
| `https://hermes-agent.nousresearch.com` | 官方安装器脚本 | 装 Hermes 时 |
| `https://github.com` | uv、Python 3.14、Hermes 源码 | 装 Hermes 时 |
| Python、Node 的包源 | Hermes 的依赖 | 装 Hermes 时 |
| `.env` 里的 `HLJ_RELAY_BASE_URL` | 模型中转站，Router 和 Worker 都走它 | 一直 |
| `https://dev-api.hunliji.com` | AgentScope 网关，查日志 | 排障时 |
| `openws.work.weixin.qq.com`、`work.weixin.qq.com`、`ilinkai.weixin.qq.com`、`wwcdn.weixin.qq.com` | 企业微信机器人的长连接和接口 | 一直 |
| `https://api.deepseek.com` | 备用线路 | 配了 `DEEPSEEK_API_KEY` 时 |
| `https://admin.hunliji.com` | H+ 客资查询 | 配了 cookie 或 token 时 |
| `HLJ_GITLAB_URL` | 自建 GitLab，建分支、提交、开合并请求 | 配了 GitLab 合并请求时 |

GitHub 在有些网络下不走代理会连不上。2026-11-27 在一个这样的网络里实测：官方安装器的地址直连正常，
`github.com` 直连超时。遇到这种情况，运行 `./install.sh` 前先给终端设好代理，
`git` 和 `curl` 会读取 `https_proxy` 这类环境变量。

## `.env`

位置是 `$HERMES_HOME/.env`。还没有这个文件时，`./install.sh` 从 `.env.example` 复制一份。已经有了的时候
（机器上原本没有 Hermes 的话，官方安装器会先建一份 500 多行的），它只把本仓库缺的变量连注释追加到末尾，
已有的行一个字不动。权限保持 600。
改完再跑一次 `./install.sh`，它会据此生成 Worker 引擎的配置。

必填的 4 个：

| 变量 | 说明 |
|---|---|
| `HLJ_RELAY_BASE_URL` | OpenAI 兼容中转站，结尾必须是 `/v1` |
| `GLM_API_KEY` | Router 和 Worker 共用的中转站 key |
| `WECOM_BOT_ID` | 企业微信智能机器人的 ID |
| `WECOM_SECRET` | 对应的 Secret |

可选的包括备用线路的 `DEEPSEEK_API_KEY`、模型名、超时、H+ 的 cookie 和 token、两个群机器人的 webhook
地址、任务面板端口。完整列表以 [.env.example](../.env.example) 为准。

同一个企业微信 Bot 同一时间只能有一个 gateway 在连。迁移时先在旧机器上 `./stop.sh`。

## AgentScope 查询密钥

AgentScope 网关会校验一把团队共用的查询密钥，仓库里不带它。每台机器导入一次：

```bash
python3 plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py import
```

密钥落在 `~/.config/hlj-ai-agents/agent-scope-sls-key`，也可以改用环境变量 `AGENT_SCOPE_SLS_API_KEY`。
Worker 在隔离的环境里查询日志，读不到 `~/.config`，所以它先用自己真实的 HOME 读出密钥，再只在内存里传给查询脚本；
这一步是自动的，不需要额外配置。
说明见 README 的[日志查询密钥](../README.md#日志查询密钥)。

## 花名名单和企微 ID

Router 用到的部门花名名单、完整回复白名单、反馈群、研发群和机器人的主群，都在 `config/private/` 下：

| 文件 | 内容 |
|---|---|
| `response_policy.yaml` | 完整回复白名单、反馈群、研发群、部门与花名 |
| `home_channel.yaml` | 机器人的主群 |

真实的这两个文件不进仓库，仓库里只有同名的 `.example.yaml`。第一次 `./install.sh` 时缺的那个会从示例复制一份。
这时机器人能启动，但消息不会发到真实的群和人。把原来的机器上的这两个文件拷过来，再跑一次 `./install.sh`。
`./doctor.sh` 的 `roster and WeCom IDs` 一行会说明现在用的是真实值还是示例值。

## GitLab 合并请求（可选）

排障结论通过复核后，Worker 可以把修复做成合并请求交给人审（见 README 的对应一节）。不配也能跑：网址留空时这一步整个不启用。

- 在 `.env` 里填 `HLJ_GITLAB_URL`、`HLJ_GITLAB_TOKEN`（api 权限）、`HLJ_GITLAB_PROJECT` 和 `HLJ_GITLAB_REVIEWERS`。
- 审核人写项目成员的用户名或数字 ID；用户名会在项目成员里精确匹配，匹配不到就不开合并请求。
- 令牌只需要 `api` 权限；它只在 Worker 进程内用作请求头，不写进任务库、报告或日志。
- 机器要能出站访问这个 GitLab 网址。`./doctor.sh` 不检查这一项。

## 可选的准备

- **代码快照**：把各仓库的只读快照放进 `repos/`，或者用 `HLJ_REPO_ROOT` 指向一个目录。
  没有时 Worker 只依据日志下结论，并标注"代码证据缺失"。

## 新机器的最短路径

```bash
git clone <仓库地址> hermes-hlj
cd hermes-hlj
./install.sh                 # 机器上没有 Hermes 时，这一步会先装 Hermes
$EDITOR ~/.hermes/.env       # 填 4 个必填值
cp <旧机器上的仓库>/config/private/*.yaml config/private/   # 花名名单和企微 ID
./install.sh                 # 再跑一次，生成 Worker 引擎配置
python3 plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py import
./doctor.sh
./start.sh
```

机器上已经有一份在用的 `~/.hermes` 时，不要直接 `./install.sh`：它会用本仓库的模板重新生成那份
`config.yaml`（原文件留作 `.bak`），并替换同名的插件和技能目录。这种机器上每一步都加 `--home <独立目录>`，
预检和启动写成 `HERMES_HOME=<独立目录> ./doctor.sh`、`HERMES_HOME=<独立目录> ./start.sh`。

想先看安装会做什么：`python3 scripts/setup_home.py --home <目录> --dry-run`。它不执行 Hermes，也不写任何文件。

## 缺东西时是什么样

| 看到什么 | 缺的是 | 怎么办 |
|---|---|---|
| `git: command not found` | git | 见[git 和 curl](#git-和-curl) |
| `curl is required to bootstrap hermes` 或 `git is required to bootstrap hermes` | curl 或 git | 同上 |
| `python3 3.9+ is required` | 没有 python3，或版本太低 | 见[python3](#python3) |
| doctor 的 `FAIL ZCode CLI`，或 worker 报 `ZCODE_EXIT_NONZERO` 且日志里有 `No such built-in module: node:sqlite` | Node 太旧，ZCode 命令行启动不了 | 重跑 `./install.sh`，它会换一个能用的 Node；都没有就先装 Node 22.13 或更新 |
| worker 报 `ZCODE_MODEL_NOT_SELECTED` | Worker 的模型配置还没生成 | 在 `.env` 里填好 `HLJ_RELAY_BASE_URL` 和 `GLM_API_KEY`，重跑 `./install.sh` |
| `[engine] none: neither ZCode nor Codex was detected`，或 doctor 的 `FAIL worker engine` | 没有可用的 Worker 引擎 | 见[Worker 引擎](#worker-引擎) |
| doctor 的 4 行 `FAIL env ...` | `.env` 没填 | 见[.env](#env) |
| doctor 的 `FAIL AgentScope query key` | 没导入查询密钥 | 见[AgentScope 查询密钥](#agentscope-查询密钥) |
| doctor 的 `WARN roster and WeCom IDs` | 花名名单和企微 ID 还是示例值，消息发不到真实的群和人 | 见[花名名单和企微 ID](#花名名单和企微-id) |
| 查询返回 `401 SLS_QUERY_UNAUTHORIZED` | 没有密钥，或查询脚本还是旧版 | 先导入密钥；再确认 `plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py` 存在 |
| 启动日志里 `No adapter could be created for any of the 1 configured platform(s)` | 企业微信凭证为空 | 填 `WECOM_BOT_ID` 和 `WECOM_SECRET` |
| 启动日志里 `No env user allowlists configured` | `.env` 里没有 `WECOM_DM_POLICY`、`GATEWAY_ALLOW_ALL_USERS` 这几行，机器人会拒绝陌生发送者 | 重跑 `./install.sh`，它会把缺的变量补进 `.env` |
| 安装 Hermes 时连不上、超时 | 网络，尤其是 GitHub | 见[网络](#网络) |
| `cannot listen on http://127.0.0.1:9120` | 任务面板的端口被占用 | 换一个 `HLJ_WORKER_DASHBOARD_PORT` |

## 这份清单验证到什么程度

2026-11-27：

- **已验证，模拟的新电脑**（macOS arm64：空的 HOME、只有出厂 PATH，看不到任何已有的 Hermes、Node、Codex）：
  `git clone` 后 `./install.sh` 自动调起官方安装器，19 分钟装好 Hermes v0.23.4（3.4GB），Node 用的是 Hermes
  自带的那份；导入查询密钥后 SLS 查询返回 200；Hermes v0.23.4 能加载 `hlj-team` 插件；不带凭证时 gateway
  能启动并正常退出。
- **已验证**：单测在 Python 3.9、3.12、3.13、3.14 上通过；Linux 容器（没有 Hermes、断网）里安装脚本、预检、
  单测通过。
- **未验证**：Linux 上 gateway 与 Worker 的运行；填入真实密钥后的端到端对话。

# 本机耦合审计

这份文档记录"从这台 Mac 搬走"时发现的所有耦合点，以及现在如何处理。
原则：**仓库里不出现任何具体机器路径、固定公网地址或密钥；机器相关值一律在安装时探测。**

## 1. 已修复的硬编码

| 位置 | 原来的值 | 现在 |
|---|---|---|
| `config.yaml` → `model.base_url` | `http://<old-relay-ip>:8080/v1` | `${HLJ_RELAY_BASE_URL}`，来自 `.env` |
| `config.yaml` → `worker.repository_root` | `/Users/<user>/Documents/Codex/repos/git.hunliji.com` | 安装时探测；默认 `$HERMES_HOME/repos` |
| `config.yaml` → `worker.codex_bin` | `/Applications/ChatGPT.app/.../codex` | 探测 PATH / ChatGPT.app，渲染为绝对路径 |
| `config.yaml` → `worker.zcode_bin` | `/Applications/ZCode.app/.../zcode.cjs` | 探测 ZCode.app，渲染 |
| `config.yaml` → `worker.zcode_node_bin` | `/Users/<user>/.hermes/tools/node-26.12.1-darwin-arm64/bin/node` | 探测 PATH / pm tools / homebrew |
| `config.yaml` → `worker.zcode_data_dir` | `/Users/<user>/.hermes/hlj-team/zcode-data` | `@HLJ_ZCODE_DATA_DIR@` → `$HERMES_HOME/hlj-team/zcode-data` |
| `config.yaml` → `worker.hermes_bin` | 源码 checkout 下的绝对路径 | 探测 `hermes` 可执行文件 |
| `config.yaml` → dashboard 口令 | 硬编码 hash + secret | `${HLJ_DASHBOARD_*}`，留空即关闭 |
| `plugins/hlj-team/__init__.py` | 上述同一批默认值 | 环境变量 + `shutil.which` + `$HERMES_HOME` 回退 |
| `plugins/hlj-team/bin/worker.py` | `ZCODE_BUILTIN_PROVIDER_CONFIG_FILE=/Applications/...` | 仅在环境变量指向的文件存在时才设置 |
| `plugins/hlj-team/dashboard.py` | `HERMES_HOME` 默认 `/Users/<user>/.hermes` | `$HERMES_HOME` 或 `~/.hermes` |
| `skills/hlj-sls-troubleshooting/SKILL.md` | `/Users/<user>/Documents/Codex/repos/...` | `$HLJ_REPO_ROOT`（默认 `/opt/hlj/repos` / 安装时探测） |
| `.env` | 真实 key、bot secret、webhook、cookie | 只提交 `.env.example` 占位符 |
| 备用线路 | 无 | DeepSeek 地址是公开固定值；只有 `DEEPSEEK_API_KEY` 从 `.env` 读取 |
| `zcode-data/provider_config.json` | 含中转站 key | 安装时从 `GLM_API_KEY` 生成，权限 600，不提交 |
| `config.yaml` → `response_policy`、`platforms.wecom.home_channel` | 真实的花名名单与企微 ID | 移到 `config/private/*.yaml`（不提交），模板里留 `@HLJ_INCLUDE name@` 标记，安装时按缩进拼回；仓库只带 `.example.yaml` |
| `skills/hlj-sls-troubleshooting/references/case-*.md` | 客户姓名、内部客户号、userId、订单号 | 换成 `[U1]` `[C1]` 这类占位符，文件按主题命名 |

## 2. 仍然是平台相关的部分

这些不是"写死地址"，而是二进制本身只存在于 macOS：

- ZCode CLI 是 `darwin-arm64` 的 Electron Node bundle；
- ChatGPT.app 里的 Codex 是 macOS 二进制；
- Hermes 的 `pm` 托管 node 也是 `darwin-arm64`。

因此这个仓库定位是**在 macOS 主机上原生运行**。换 Linux 主机时需要换 Worker 引擎
（Codex 的 linux 构建），这也是为什么仓库里没有把 ZCode 放进代码或镜像。

## 3. 安装时探测规则

`scripts/setup_home.py` 的优先级：

1. 显式环境变量：`HLJ_ZCODE_BIN`、`HLJ_ZCODE_NODE_BIN`、`HLJ_CODEX_BIN`、`HLJ_HERMES_BIN`、`HLJ_REPO_ROOT`
2. macOS 默认安装位置（`/Applications/ZCode.app`、`ChatGPT.app`）
3. PATH（`node`、`codex`、`hermes`）
4. `~/.hermes/tools/node-*/bin/node`
5. `$HERMES_HOME/repos`

探测结果写入 `$HERMES_HOME/hlj-team/install-manifest.json`，`doctor.sh` 会读取并校验。

## 4. 每次提交前的自动检查

```bash
./scripts/audit-local-refs.sh
python3 -m unittest discover -s tests -v
```

检查项：`/Users/`、`/Applications/`、`/opt/homebrew/`、旧中转站 IP、`wang/Documents`、
密钥形态字符串。

## 5. 还没解决的可用性单点

中转站仍是单个公网 HTTP 端点，没有域名、TLS 和失败切换。它挂掉时 Router 和 Worker
会同时失败。这属于部署问题，不是代码耦合；建议后续换成带域名和健康检查的网关。

## 6. clone 带不走的东西

`git clone` 只带走代码。机器上要有的软件、每台机器要填的配置、要能访问的地址，连同每项的检查命令和
缺东西时的报错样子，统一写在 [REQUIREMENTS.md](REQUIREMENTS.md)。`./doctor.sh` 会检查其中装完之后能检查的部分。

和安装器有关的两个行为：
`python3 scripts/setup_home.py --home <dir> --dry-run` 不执行任何 Hermes 命令，也不写文件。真实安装会用 `plugins list` 在目标
profile 里做一次健康探测（必须在目标里做：pm 启动器拒绝尚未 provision 的 profile，venv 二进制则
都能跑），Hermes 因此会在这一步或第一次 `./start.sh` 时给新 profile 铺运行环境（数百 MB、需要联网）。

官方安装器的引导分支（机器上完全没有 Hermes）还没有在真实的新机器上实测过；
目前只验证了它缺 `curl` 时会给出明确提示并退出。

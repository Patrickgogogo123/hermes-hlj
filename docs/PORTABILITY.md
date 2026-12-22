# 本机耦合审计

这份文档记录"从这台 Mac 搬走"时发现的所有耦合点，以及现在如何处理。
原则：**仓库里不出现任何具体机器路径、固定公网地址或密钥；机器相关值一律在安装时探测。**

## 1. 已修复的硬编码

| 位置 | 原来的值 | 现在 |
|---|---|---|
| 模型地址 | `http://<old-relay-ip>:8080/v1` | `${HLJ_RELAY_BASE_URL}`，来自 `.env`；留空时 ZCode 引擎用桌面版 ZCode 的模型设置 |
| `worker.repository_root` | `/Users/<user>/Documents/Codex/repos/git.hunliji.com` | 安装时探测；默认 `$HLJ_HOME/repos` |
| `worker.codex_bin` | `/Applications/ChatGPT.app/.../codex` | 探测 PATH / ChatGPT.app，写入安装清单 |
| `worker.zcode_bin` | `/Applications/ZCode.app/.../zcode.cjs` | 探测 ZCode.app，写入安装清单 |
| `worker.zcode_node_bin` | `/Users/<user>/.hermes/tools/node-26.12.1-darwin-arm64/bin/node` | 探测 PATH / `~/.local/share/zcode-node` / homebrew |
| `worker.zcode_data_dir` | `/Users/<user>/.hermes/hlj-team/zcode-data` | `$HLJ_HOME/hlj-team/zcode-data` |
| `worker.hermes_bin`、企微平台凭证、路由模型 | Hermes 可执行文件、Bot ID、`HLJ_ROUTER_MODEL` | 已随聊天框架入口一起移除：入口只有本机面板 |
| 配置目录 `HERMES_HOME` | `/Users/<user>/.hermes` | `HLJ_HOME`，默认 `~/.hlj` |
| 旧面板的口令 | 硬编码 hash + secret | 不再需要：面板只绑 `127.0.0.1`，写接口校验同源和页面自己的请求头 |
| `plugins/hlj-team/launcher.py` | 上述同一批默认值（原在插件入口里） | 进程环境 + `.env` + 安装清单，回退到文档化的默认值 |
| `plugins/hlj-team/launcher.py`（readiness） | `ZCODE_BUILTIN_PROVIDER_CONFIG_FILE=/Applications/...` | 仅在环境变量指向的文件存在时才设置 |
| `skills/hlj-sls-troubleshooting/SKILL.md` | `/Users/<user>/Documents/Codex/repos/...` | `$HLJ_REPO_ROOT`（安装时探测） |
| `.env` | 真实 key、bot secret、webhook、cookie | 只提交 `.env.example` 占位符 |
| 备用线路 | 无 | DeepSeek 地址是公开固定值；只有 `DEEPSEEK_API_KEY` 从 `.env` 读取 |
| `zcode-data/provider_config.json` | 含中转站 key | 安装时生成：填了中转站从 `GLM_API_KEY` 生成，否则复制桌面版 ZCode 的模型设置（含其 key）；权限 600，不提交 |
| 花名名单与企微 ID | 真实的部门、群、机器人 ID | 已移除：面板不按人、不按群路由。单测会确认仓库里没有企微 ID |
| `skills/hlj-sls-troubleshooting/references/case-*.md` | 客户姓名、内部客户号、userId、订单号 | 换成 `[U1]` `[C1]` 这类占位符，文件按主题命名 |

## 2. 仍然是平台相关的部分

这些不是"写死地址"，而是二进制本身只存在于 macOS：

- ZCode CLI 是 `darwin-arm64` 的 Electron Node bundle；
- ChatGPT.app 里的 Codex 是 macOS 二进制。

因此这个仓库定位是**在 macOS 主机上原生运行**。换 Linux 主机时需要换 Worker 引擎
（Codex 的 linux 构建），这也是为什么仓库里没有把 ZCode 放进代码或镜像。

## 3. 安装时探测规则

`scripts/setup_home.py` 的优先级：

1. `.env` 或进程环境里的显式值：`HLJ_ZCODE_BIN`、`HLJ_ZCODE_NODE_BIN`、`HLJ_CODEX_BIN`、`HLJ_REPO_ROOT`
2. macOS 默认安装位置（`/Applications/ZCode.app`、`ChatGPT.app`）
3. PATH（`node`、`codex`）
4. `~/.local/share/zcode-node`、`/usr/local`、`/opt/homebrew` 下的 `node-*/bin/node`
5. 代码快照：`~/Documents/Codex/repos/git.hunliji.com`、`~/hlj-repos`、`$HLJ_HOME/repos`；都没有时新建 `$HLJ_HOME/repos`。
   不会指向某个仓库检出里的 `repos/`：检出可能是随时会删的工作树。

探测结果写入 `$HLJ_HOME/hlj-team/install-manifest.json`，启动器、面板和 `doctor.sh` 都读它。

运行时读配置的顺序是：进程环境里的值优先，其次 `.env`，最后是安装清单里探测到的路径。
`.env` 里同一个变量写了两遍时，安装器、启动器和 Worker 都以先出现的那一行为准。

## 4. 每次提交前的自动检查

```bash
./scripts/audit-local-refs.sh
python3 -m unittest discover -s tests -v
```

检查项：`/Users/`、未许可的 `/Applications/`、`/opt/homebrew/`、旧中转站 IP、`wang/Documents`、
密钥形态字符串，以及代码文件里不许再出现聊天框架的名字。

## 5. 还没解决的可用性单点

自建中转站（填了 `HLJ_RELAY_BASE_URL` 才会用到）仍是单个 HTTP 端点，没有域名、TLS 和健康检查。
它挂掉时 Worker 的主线路失败，配了 `DEEPSEEK_API_KEY` 才会切走。这属于部署问题，不是代码耦合。
现在的默认做法是不填中转站，让 ZCode 引擎直接用桌面版 ZCode 的模型设置。

## 6. clone 带不走的东西

`git clone` 只带走代码。机器上要有的软件、每台机器要填的配置、要能访问的地址，连同每项的检查命令和
缺东西时的报错样子，统一写在 [REQUIREMENTS.md](REQUIREMENTS.md)。`./doctor.sh` 会检查其中装完之后能检查的部分。

安装不下载任何东西，也不启动任何模型。`python3 scripts/setup_home.py --home <dir> --dry-run` 不写任何文件。
从旧目录迁移（`--adopt-from`）只读旧目录。

## 7. 不宜随手改的名字

- `plugins/hlj-team/`：bin/botrun.py 是每个回合的入口，路径写死在 bothost 里。
- 任务号前缀 `HLJ-` 和环境变量前缀 `HLJ_`：任务库里已有的记录带着它们。
- 仓库名 `hermes-hlj`：GitHub 远端和已有的检出用的是这个名字。

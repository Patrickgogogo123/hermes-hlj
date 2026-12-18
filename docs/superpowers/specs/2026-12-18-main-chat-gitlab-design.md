# 主聊天总控 + GitLab 账号拉取 设计

日期：2026-12-18　状态：已确认，开始实施　范围：面板内新增主聊天页与总控能力；面板内配置 GitLab 账号并拉取该账号下全部仓库

## 1. 背景与现状

- 面板右下角有「AI 助手」（`plugins/hlj-team/botassist.py`）：12 个工具（看现状、建 bot、改 bot、连线/断线、加出口、拿掉节点、监控群、写守则、存密钥、试密钥、列事项），模型与服务商在 `hlj-team/assist.json`；界面是悬浮窗，聊天记录只在浏览器 `localStorage`（`hlj-assist`，最近 40 条）。
- 事项操作已有面板接口：`POST /api/items/<n>/comment|cancel|done|retry|type`、`POST /api/asks/<id>`（回答提问、确认或拒绝推送/MR）、`POST /api/chats`（对 bot 说话）、`POST /api/turns/<id>/stop`；`botview.item_detail` 已给出阶段、定位报告、裁定、修复、出口、待确认项。
- GitLab 上传已有：`botgitlab.open_merge` 用 `GITLAB_TOKEN` + `HLJ_GITLAB_HOST`（默认 `git.hunliji.com`，可用 `HLJ_GITLAB_API` 覆盖）走 Commits API 提交到新分支再建 MR；`botgitlab.check_token` 验证令牌。
- 拉仓库只有命令行 `./init.sh`（`scripts/init_env.py` 的 `account_repos` / `sync_repos`）：每页 100 个且不翻页；克隆不带令牌（`GIT_TERMINAL_PROMPT=0`），私有仓库会失败；面板里没有账号配置和拉取入口。

## 2. 目标与非目标

目标：
1. 主聊天页成为默认入口，总控能操作面板里所有已有能力，并能回答「某个问题到哪一步了」。
2. 面板/主聊天里配置 GitLab 账号（地址 + 令牌），一键拉取该账号下全部仓库到代码快照目录。
3. 上传（提交 + MR）沿用同一账号的令牌。
4. 对话记录存在服务端。

非目标：不改流程图校验与角色体系；不新增「总控 bot」节点；不把面板改成 MiniMax Code 的 Bot/Mini App；不执行仓库脚本、不跑测试；不替流程下结论；不改 `scripts/init_env.py` 的命令行拉取（后续可统一到 `botgit`）。

## 3. 模块与文件归属（并行工作单元，互不重叠）

| 单元 | 只允许改的文件 | 职责 |
|---|---|---|
| gitlab | `plugins/hlj-team/botgit.py`（把桩换成实现）、`tests/test_botgit.py`（新增） | GitLab 账号状态/验证/保存、枚举项目、同步仓库、后台拉取任务 |
| assist | `plugins/hlj-team/botassist.py`、`tests/test_botassist.py` | 总控工具集、服务端对话记录、对外动作确认规则 |
| api | `plugins/hlj-team/dashboard.py`、`tests/test_dashboard.py` | 新路由、`ops` 接线、事项进度整理 |
| page | `plugins/hlj-team/panel_page.py`、`tests/test_panel_logic.py` | 主聊天页、顶栏切换、GitLab 账号弹窗与拉取进度；去掉悬浮助手 |

合并方式：各单元在各自的仓库副本里改自己负责的文件，测试通过后按文件合并回主克隆，再跑全量测试。

## 4. 接口约定

### 4.1 `plugins/hlj-team/botgit.py`（gitlab 单元）

```python
HOST_ENV = "HLJ_GITLAB_HOST"; TOKEN_ENV = "GITLAB_TOKEN"; API_ENV = "HLJ_GITLAB_API"
DEFAULT_HOST = "git.hunliji.com"
ACCOUNT_FILE = "gitlab-account.json"; PULL_FILE = "gitlab-pull.json"   # 都在 config["data_dir"] 下，权限 600

def account_status(config) -> dict
def verify_token(config, token: str = "") -> dict
def save_account(config, host: str = "", token: str = "") -> dict
def account(config, action: str = "status", host: str = "", token: str = "") -> dict   # status | verify | save
def list_projects(config, token: str | None = None) -> list[tuple[str, str]]            # [(path_with_namespace, http_url_to_repo)]
def sync_repos(root, repos, token, progress=None) -> dict
def start_pull(config) -> dict
def pull_status(config) -> dict
```

- `account_status` → `{"ok": True, "host": str, "default_host": str, "has_token": bool, "from_shell": bool, "account": str, "repo_root": str, "repos": int}`；`account` 是上次验证成功时缓存的用户名，没有则空串。
- `verify_token` → `{"ok": True, "username": str, "message": str}`；失败 → `{"ok": False, "error": str, "code": str}`。`token` 为空时用已保存的令牌。
- `save_account`：给了 `token` 先验证，失败则什么都不写；`host` 写进 `HLJ_GITLAB_HOST`、`token` 写进 `GITLAB_TOKEN`（都走 `botkeys.save(config["home"], ...)`）；成功后把用户名缓存进 `gitlab-account.json`。返回 `account_status` 加 `message`。返回值、日志、报错里永不出现令牌。
- `list_projects`：`GET {api}/projects?membership=true&simple=true&per_page=100&page=N`，按 `X-Next-Page` 翻页直到结束（上限 200 页）；失败抛 `botgitlab.GitlabError`。
- `sync_repos(root, repos, token, progress=None)`：缺失的 `git clone --depth 1 --quiet <url> <root/name>`；已有的 `git fetch --depth 1 origin <当前分支>`，干净且落后则 `reset --hard FETCH_HEAD`；有本地改动则跳过并记一条问题；非 git 目录且非空则跳过。`progress(done, total, name, state)`，`state` ∈ `cloned|updated|current|skipped|failed`。返回 `{"cloned": n, "updated": n, "current": n, "skipped": n, "failed": n, "problems": [str]}`。
  - 令牌传递：一次性 askpass 脚本（放在权限 700 的临时目录）加环境变量 `GIT_ASKPASS`、`HLJ_GIT_USER=oauth2`、`HLJ_GIT_TOKEN`；命令行用 `git -c credential.helper= -c core.askPass=<脚本>`，`GIT_TERMINAL_PROMPT=0`。令牌不进 argv、远端地址（`origin` 保持干净的 `http_url_to_repo`）、日志和问题列表。
- `start_pull`：同一 home 同时只允许一个任务；后台守护线程执行「枚举 → 同步」，状态写进内存和 `gitlab-pull.json`（600）。→ `{"ok": True, "started": True, "job": str}` 或 `{"ok": False, "error": str}`（如没有令牌、已有任务在跑）。
- `pull_status` → `{"ok": True, "running": bool, "job": str, "total": int, "done": int, "current": str, "cloned": int, "updated": int, "current_count": int, "skipped": int, "failed": int, "problems": [str], "started_at": str, "ended_at": str, "error": str}`；没有任务时 `running=False`、计数为 0。

### 4.2 `plugins/hlj-team/botassist.py`（assist 单元）

服务端记录（`$HLJ_HOME/hlj-team/assist-chat.json`，`botkeys.write_json` 写，权限 600，保留最近 60 条）：

```python
CHAT_FILE = "assist-chat.json"; CHAT_KEEP = 60
def history(config) -> list[dict]                       # [{"role": "user"|"assistant", "text": str, "actions"?: [str], "err"?: bool}]
def append(config, role, text, actions=None, err=False) -> None
def clear_history(config) -> bool
def run(config, text, history, ops)                     # history 为 None → 读写服务端记录；给了列表 → 只当上下文，不落盘
```

`run` 的返回值与现有行为一致：`({"ok": True, "reply": str, "actions": [str]}, 200)` 或 `({"ok": False, "error": str}, 200)`。

新增工具（名字固定；每个工具通过 `ops[名字]` 调面板自己的函数，`ops` 缺键时返回 `{"ok": False, "error": "面板没有提供这个能力。"}`）：

| 工具 | 参数 | ops 键 | 作用 |
|---|---|---|---|
| `item_progress` | `query: str`（编号或关键词） | `item_progress(query)` | 查事项到哪一步 |
| `create_item` | `text: str` | `create_item(text)` | 对流程图上的采集 bot 说话，小队照常切事项派发 |
| `comment_item` | `number: int, text: str` | `comment(number, text)` | 评论 |
| `retry_item` | `number: int` | `retry_item(number)` | 重试失败的环节 |
| `close_item` | `number: int, status: "canceled"\|"done", reason: str = ""` | `close_item(number, status, reason)` | 取消或标记完成 |
| `set_item_type` | `number: int, task_type: debug\|consultation\|requirement` | `set_type(number, {"task_type": ...})` | 改类型（未送出前） |
| `answer_ask` | `ask_id: str, text: str = "", choice: int = null, confirmed: bool = false` | `answer_ask(ask_id, choice, text, confirmed)` | 回答 bot 提问；确认或拒绝推送/MR |
| `stop_turn` | `turn_id: str` | `stop_turn(turn_id)` | 停止正在跑的回合 |
| `gitlab_account` | `action: status\|verify\|save, host: str = "", token: str = ""` | `gitlab_account(action, host, token)` | GitLab 账号 |
| `pull_repos` | 无 | `gitlab_pull_start()` | 开始拉取全部仓库 |
| `pull_status` | 无 | `gitlab_pull_status()` | 拉取进度 |

- 每个 ops 返回 `dict` 或 `(dict, status)`，工具结果统一整理成字典再交给模型；`actions` 里追加一句中文说明做了什么。
- 对外动作规则：`answer_ask` 面对的不是提问而是推送/MR 确认时，必须先向主人复述要发出去的内容，等主人明确确认后再带 `confirmed=true` 调用；没带 `confirmed` 时 `ops["answer_ask"]` 会拒绝并返回说明。
- 提示词（`SYSTEM`）升级为总控：先看现状、缺信息先问、不替流程下结论、对外动作先确认、令牌只说存进了哪个变量、说话简短用中文。
- 原有 12 个工具、`ROUNDS`、`MAX_ACTIONS`、历史截断规则保持不变。

### 4.3 `plugins/hlj-team/dashboard.py`（api 单元）

- 顶部 `import botgit`。
- `assist_run(payload)` 不再使用页面传来的 `history`（以服务端为准），`ops` 增加：`item_progress`、`create_item`、`comment`、`retry_item`、`close_item`、`set_type`、`answer_ask`、`stop_turn`、`gitlab_account`、`gitlab_pull_start`、`gitlab_pull_status`。
  - `_assist_item_progress(query)`：编号 → 该事项；关键词 → 在标题/描述里不区分大小写匹配；唯一命中给详情，多个命中给最多 5 行（编号、标题、状态、阶段），没有命中给空列表和一句说明。详情是 `item_view` 的精简：编号、标题、状态、类型、阶段、负责人、定位报告（名字、状态、一句话结论）、裁定（结论、是否资料不足、缺口）、修复、出口（名字、状态、结果）、待答提问与待确认（id、kind、问题）、最近 5 条评论、最近 8 条经过。
  - `_assist_create_item(text)`：流程图上没有采集 bot 时返回 `{"ok": False, "error": "流程图上没有采集 bot。"}`；否则 `bothost.say(config, bot_id, text)` 并回 `{"ok", "bot", "turn_id", "started", "error"?}`。
  - `answer_ask` 接线：先 `botstore.ask(_db(), ask_id)`；不是 `question` 且 `confirmed` 不为真 → `{"ok": False, "error": "这是对外动作：先把要发出去的内容告诉主人，等主人明确确认后再试。"}`；否则 `bothost.answer(...)`。
- 新路由（演示模式一律 409）：

| 方法与路径 | 请求体 | 返回 |
|---|---|---|
| `GET /api/assist/history` | — | `{"ok": True, "history": [...]}` |
| `POST /api/assist` | `{"text": str}` | `{"ok": True, "reply": str, "actions": [str]}` 或 `{"ok": False, "error": str}` |
| `POST /api/assist/clear` | — | `{"ok": True}` |
| `GET /api/gitlab/account` | — | `botgit.account(config, "status")` |
| `POST /api/gitlab/account` | `{"host"?: str, "token"?: str, "verify_only"?: bool}` | `botgit.account(config, "verify" 或 "save", host, token)` |
| `GET /api/gitlab/pull` | — | `botgit.pull_status(config)` |
| `POST /api/gitlab/pull` | — | `botgit.start_pull(config)` |

写接口沿用现有的 `X-HLJ-Panel: 1` + 同源校验。

### 4.4 `plugins/hlj-team/panel_page.py`（page 单元）

- 顶栏加「主聊天 / 流程图」切换；`S.view` 增加 `'chat'`，默认 `'chat'`；`renderMain()` 在 `'chat'` 时渲染主聊天页，其余不变；顶栏 Home 键回到流程图。
- 去掉悬浮助手（`#assist-fab`、`#assist`、`.assist*` 样式、`assistLoad/Save/Toggle/Greet/Line/Render/Send`、`ASSIST_STORE`、相关按键绑定）。
- 主聊天页：标题「主聊天」+ 模型标签（`GET /api/assist`）+「清空对话」（`POST /api/assist/clear`）+「GitLab 账号」；消息区渲染 `GET /api/assist/history`（用户/助手气泡、助手动作列表、错误样式）；输入框回车发送 `POST /api/assist {text}`，发送中禁用，结束后刷新 `/api/state`。
- GitLab 账号弹窗：地址（默认 `git.hunliji.com`）、令牌（密码框）、「验证」（`verify_only`）、「保存」、「拉取全部仓库」；显示状态（有没有令牌、账号名、快照目录、已克隆仓库数）；拉取中每 2 秒轮询 `GET /api/gitlab/pull`，显示进度（`done/total`、当前仓库、问题列表）。
- 演示模式：主聊天与 GitLab 弹窗只提示「演示模式只用来查看」。
- 现有测试靠脚本里的固定标记取片段（`const OUTLET=`、`const STATE=`、`const LANES=`、`const esc=`、`function outletOf(id){`、`function thumb(b){`、`function layout(flow,room){`、`// One sentence on how work goes down the flow`、`function selTools(){`、`// A pipe between two bots`、`// ---- the flow as the owner draws it`、`// A line being dragged follows the pointer`、`function nameOf(id){`、`function avatar(bot,cls){`、`function nodeState(b){`、`// Where every card goes`、`function flowText(){`、`function outletSecretHtml(`、`// A way out's settings`、`// ---- the ways out`、`async function showOutlet(id){`、`function showSettingsTab(`、`async function saveSoul(reset){`、`// ---- 新手指引`、`// ---- wiring`），这些标记不能改名或删除。

## 5. 数据与文件

| 文件 | 位置 | 权限 | 内容 |
|---|---|---|---|
| `assist-chat.json` | `$HLJ_HOME/hlj-team/` | 600 | 主聊天最近 60 条 |
| `gitlab-account.json` | `$HLJ_HOME/hlj-team/` | 600 | `{"username": str}` |
| `gitlab-pull.json` | `$HLJ_HOME/hlj-team/` | 600 | 最近一次拉取任务的状态 |
| 代码快照 | `$HLJ_HOME/repos/<组>/<仓库>` | — | 浅克隆，只读用途 |

## 6. 安全

- 令牌只按变量名读取，只写 `.env`（600）；接口、页面、助手回复、动作列表、报错、日志都不出现令牌。
- 克隆与更新不执行仓库里的任何脚本，不改代码快照以外的文件；令牌不写进 `.git/config`。
- 主聊天不替流程下结论、不直接改代码、不跑测试；对外动作需要主人明确确认。
- 写接口只接受面板页面自己的请求。

## 7. 实施与验收

1. 四个单元并行实现（各副本内自测）→ 按文件合并 → 全量 `python3 -m unittest discover -s tests -p 'test_*.py'` → `./scripts/audit-local-refs.sh`。
2. 单测用本地假 GitLab（`http.server`）和本地裸仓库/文件地址，不联网；克隆的令牌传递用 mock 或 askpass 脚本自测断言「argv、远端地址、输出里没有令牌」。
3. 真实拉取需要主人在页面填令牌后点「拉取全部仓库」；实现方不代填、不索要令牌。
4. 合并并测试通过后重启面板验证 `/api/health`、主聊天页与账号弹窗。

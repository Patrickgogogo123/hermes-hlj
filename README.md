# hermes-hlj

HLJ 排障的 **bot 小队**。出厂是六个 bot 在一块本机面板里接力：采集（出厂跑在 MiniMax M4 上，名字跟角色走、不跟模型走）收下反馈群的消息，
把同事说的话切成事项派出去；Qwen、DS、GLM 各自独立查日志、数仓和代码，各交一份报告；GLM 5.4 对照上游交来的报告裁定。裁定之后，事项按它的类型走出不同的出口：
**排障**交给 Fixer 在工作副本里改代码，再到 GitLab 建合并请求；**使用咨询**用 webhook 把回复推到群；**需求**写成一份 `spec.md` 存在本机。
谁在上游、谁在下游、从哪里出去，画在页面的流程图上，像 Simulink 一样可以拖拽修改；密钥和模型也在页面上配。
面板的样式和交互照 Orca 的 bot 模式做，不依赖任何聊天框架。

> **已经在真实环境里跑通。** 反馈群的读取由面板外的巡检代理负责：它用 computer use 操作无影云云手机里的企业微信，
> 定时（当前每 20 分钟一轮）把两个群的新消息读回来、逐张点开图片大图看清，再贴进采集 bot 的聊天；采集 bot 切成事项，下游查证、裁定、建 MR。
> 排障的合并请求已经真实建到 git.hunliji.com 上（分支 `hlj/fix-<编号>`）。面板默认打开的是「主聊天」：说要做什么（新建事项并派给小队、操作事项、建 bot、配出口、存密钥、
> 写某个 bot 自己的守则），或者问「某个问题继续到哪一步了」，它追问细节后替你动手。主聊天右上角的「GitLab 账号」里填令牌、选本地保存位置（地址固定显示，要换改本机 `.env` 里的 `HLJ_GITLAB_HOST`），
> 点「拉取全部仓库」就把这个账号能看到的仓库都拉成代码快照放进那个位置，上传（提交 + 合并请求）用的是同一把令牌。
> 每个 bot 的提示词是两层的：这一级共用的定位词 + 这个 bot 自己的守则。

> 仓库名里的 hermes 是历史遗留：这套流水线最初挂在 Hermes 下接企业微信消息，现在入口只有面板。

> 不是安装包，也不是 Docker 镜像。就是普通的 GitHub 项目：`git clone` → `./install.sh` → `./init.sh` → `./start.sh`。
> bot 小队已经合进默认分支 `main`，直接 clone 就是这条线；开发中的版本在 `feat/bots-runner`。

## 想做成什么

```
巡检代理（面板外，computer use 读无影云里的企业微信，定时一轮）
  └─ 贴进采集的聊天 ──► 采集 ──► 新消息入库 ──► 切成事项 ──► 派发
                                                               │
                 ┌─────────────────────────────────────────────┤
              Qwen（自己的聊天）   DS（自己的聊天）   GLM（自己的聊天）
              查日志、查数仓、读代码，各交一份报告，互相看不到
                 └──────────────────────┬──────────────────────┘
                                     GLM 5.4 ── 对照上游的报告裁定 ── 校验
                                                   │
                        ┌──────────────────────────┼───────────────────────────┐
                     排障（debug）            使用咨询（consultation）          需求（requirement）
                        │                          │                           │
                   Fixer ── 在工作副本里改代码      群消息（webhook）            spec.md（写在本机）
                        │                          推群或等你确认               不用确认
                   GitLab 合并请求 ── 等你确认
```

任何一步卡住，这件事就变成「需要你」：有提问卡等你回答、有推送或合并请求等你确认，或者缺密钥、缺权限。
谁接着谁，靠脚本和事项表，不靠 bot 之间互相喊话。

## 出厂的六个 bot

| id | 名字 | 模型 | 干什么 |
|---|---|---|---|
| `m4` | 采集（原 M4） | `MiniMax-M4` | 采集与分发：收下巡检贴进来的反馈群消息，切成事项并派出去（名字跟角色走，换模型不换职责） |
| `qwen` | Qwen | `MiniMax-M3.1-Flash` | 定位：独立查日志、查数仓、读代码 |
| `ds` | DS | `deepseek-v4.1-flash-1017` | 定位：同上 |
| `glm` | GLM | `glm-5.3-flash` | 定位：同上 |
| `glm54` | GLM 5.4 | `glm-5.4` | 裁定：对照上游的报告裁定，按事项的类型交出结论和两段稿子（给同事的回复、给研发的报告） |
| `fixer` | Fixer | `glm-5.4` | 修复：只接排障，在代码的工作副本里改代码，交出修复（和 GLM 5.4 共用一把密钥） |

一个 bot 就是流程图上的一个节点，只有四种角色：**采集**（把读到的事建成事项派下去）、**定位**（查日志、查数仓、读代码，交一份报告）、
**裁定**（对照上游交来的东西下结论）、**修复**（在工作副本里改代码）。并列的定位员互相看不到对方的报告；每个 bot 只看得到流程图上排在它上游的 bot 交来的东西。
每个 bot 怎么做事写在 `plugins/hlj-team/bots/<id>/SOUL.md`：我是谁、我怎么干活、我从不做什么。

## 事项的类型和三个出口

事项有三种类型，采集 bot 建事项时判，判错了在事项页上改（已经有东西送出去之后不能再改）。裁定之后，事项按类型从流程图的**出口**送出去：

| 类型 | 出厂接法 | 出去的是什么 |
|---|---|---|
| **排障**（`debug`）：出了故障、报错、结果不对 | GLM 5.4 → Fixer → **GitLab MR** | Fixer 在工作副本里改好的代码：用 Commits API 提交到新分支 `hlj/fix-<编号>`，再开一个合并请求。MR 的描述里是修复摘要、裁定（根因、位置、证据）和「没有跑测试」 |
| **使用咨询**（`consultation`）：问怎么用、功能是什么意思 | GLM 5.4 → **群消息** | 裁定写给同事的那段回复，用群机器人 webhook 推到群里 |
| **需求**（`requirement`）：想新增或改动功能 | GLM 5.4 → **spec.md** | 裁定写的规格说明（背景、要做成什么、验收标准），写进 `$HLJ_HOME/hlj-team/items/<编号>/spec.md` |

- **出口是流程图上的节点**，和 bot 一样能拖、能连线、能拿掉、能再从「加节点」里放回来。点开一个出口能改它接哪几类事项；
  GitLab 出口还能改目标分支（默认 `master`），群消息出口还能选用哪个群的机器人（默认反馈群那个地址）。
  只有裁定和修复能连到出口，出口后面不能再接东西。
- **同一种出口可以放任意多个**：比如两个群消息，一个只接使用咨询、推反馈群，另一个只接排障、推研发群——每个出口各自设置接哪几类、用哪个地址、打到哪个分支。
- **出口要用的密钥就在出口的设置里配**，跟给 bot 配密钥一样：GitLab 出口里粘贴 `GITLAB_TOKEN`，群消息出口里粘贴机器人的推送地址。
  都有「验证」（GitLab 会真的去问一次，只回你能不能用；群地址只看格式，不发任何消息）和「保存」——只写进本机 `.env`（权限 600），
  页面不显示、不记住这个值，报错里也从来不会有它。
- **不接这类事项的节点不参与**：比如使用咨询到了 Fixer 面前，Fixer 记一笔「未参与」，事项接着往下走。
- **推群和建 MR 默认等你确认**（`HLJ_BOT_PUSH=ask`）：事项页上出现「推送」「不推送」或「创建 MR」「不创建」。`spec.md` 只写本机，不用确认。
- **裁定是「资料不足」时不做修复、不提 MR、不写 spec**：原因都没定下来，改代码就是猜。给同事的回复仍然可以推群，那是把缺的信息问回来的办法。
- **流程图上没有出口时走原来的路**：两段稿子推两个群。改图之前已经在路上的事项按它自己的那份流程走完，不受影响。
- GitLab 出口直接接在裁定下面、中间没有 Fixer 时，MR 里只放一份定位报告（`hlj-reports/<编号>.md`）。


在页面上「加一个 bot」可以建新的节点：选角色，填服务商和模型 ID。新建的 bot 存在本机的库里，随时可以放到流程图上或从图上拿掉。
模型不用背 ID：窗口里有一排厂商（智谱、通义千问、DeepSeek、MiniMax、Kimi、OpenAI、Claude、Gemini、Grok），点哪家就列出那家现在在卖的主力型号，
再点一个型号，服务商、模型 ID 和适合这个角色的参数一起填好。预设读自各家公开的型号页（2026 年 12 月核对），也可以直接填别的模型 ID。

**五条带是固定的，带上的 bot 不是。** 想让一个 bot 换个角色干别的活，在它的设置里选「演哪个角色」就行：卡片挪到那条带上，
下一轮就按新角色的工具和规矩干活（采集是流程的入口，不在此列）。比如把 DS 换成裁定，它就从定位带挪到裁定带，和 GLM 5.4 一起对照报告；
一个 bot 想演修复、又想自己换模型，都在同一个窗口里改。

## 定下来的几件事

- **定位员各自独立查完，裁判对照上游交来的报告裁定。** 不让它们先商量出一个答案。
- **流程的形状是数据，不是代码。** 谁连着谁画在页面上，存在 `$HLJ_HOME/hlj-team/workflow.json`。每件事在派出去的时候记下当时的流程，
  之后改图不影响已经在路上的事。
- **只从无影云里读，不碰桌面版的企业微信。** 读群不写进仓库代码：面板外的巡检代理用 computer use 操作无影云云手机里的企业微信，
  定时读两个群（图片逐张点开大图看清），把新消息贴进采集 bot 的聊天。采集 bot 只见到贴进来的字，不去碰任何窗口。
- **页面上只留 bot 小队。** 原来的任务看板从页面移走，代码和接口都保留。
- **事项按类型走出不同的出口：排障到 GitLab MR，使用咨询到群，需求到 spec.md。** 推群和建合并请求是对外动作，
  `HLJ_BOT_PUSH=ask`（默认）时它们停下来等你确认；之后可以改成 `auto`。
- **修复由 bot 写，但不跑测试，也不执行仓库里的任何命令。** 它只在工作副本里改文件；MR 里写明「没有跑测试」，合并与否由人决定。
- **采集的节奏在面板外。** 定时巡检不是面板里的一个开关，而是外面跑着的自动化（当前每 20 分钟一轮）；它读到的去重基线记在
  `~/.hlj/monitor-state.json`。面板右栏的「自动化」卡片只管面板自己的手动触发，与外部巡检互不相干。

这些是设计上的决定，都已落地。

## 现在做到哪

分五步做，每步测试全绿才提交。

| 步 | 内容 | 状态 |
|---|---|---|
| 1 | 数据层和视图推导：`botstore.py`、`bots/`、`botview.py` | 完成 |
| 2 | 页面：侧栏、聊天、事项、右栏、演示模式；一轮对话怎么开始、怎么停、怎么收尾 | 完成 |
| 3 | 调模型、一轮对话的执行器、定位和裁判的工具、派发和汇合 | 完成 |
| 4 | 读反馈群：面板外的巡检代理用 computer use 读无影云里的企业微信，贴给采集 bot（不在仓库代码里） | 完成（在面板外） |
| 5 | 推送开关、出口配置、安装和体检、文档 | 完成：推送开关生效，出口在页面上配（密钥、分支、接哪几类），GitLab 出口已在 git.hunliji.com 真实建过 MR |

所以现在的实际情况是：

- 页面、演示模式、图片上传、给事项写评论、把事项标记完成或取消，都可以用，有测试。
- **对 bot 说话，它会真的去查。** 定位员各自查日志、查数仓、读代码，交报告或者向你提问；裁判对照上游交来的报告裁定。
  回合预算用完时会被点名把报告交上来，不会把已经查到的东西丢掉。
- **反馈群已经接上了。** 外部巡检每 20 分钟读一遍「新云犀-使用反馈群」和「门店新系统-反馈群」，图片点开大图看，新消息贴给采集 bot；
  采集 bot 切成事项派下去，全程不需要人搬消息。
- **密钥、模型、流程都能在页面上改。** 没密钥的卡片点一下就配，可以先验证再保存；每个 bot 的模型、服务商、名字、角色在它的设置里改；
  「编辑流程」可以拖动卡片、连线、加节点、拿掉节点，每个动作做完就保存。
- **报告和裁定带结构化的缺口。** 定位员写「证据不足」必须列出缺什么、怎么补上；裁判判「资料不足」也一样，页面上直接列出还缺哪些信息。
- **事项按类型送出去。** 排障的由 Fixer 在工作副本里改代码，再到 GitLab 建 MR；使用咨询的用 webhook 推到群；需求的写成 `spec.md`。
  `HLJ_BOT_PUSH=ask`（默认）时推群和建 MR 等你确认。真实的合并请求已经在 git.hunliji.com 的真仓库上建出来并核对过。
- **提示词是两层的。** 每一级共用一份定位词（角色决定），每个 bot 可以在设置里写「自己的守则」叠在上面；清掉就回到只用层级定位词。
- **顶栏的「主聊天」是总控。** 用对话就能新建事项并派给小队、查某个事项到哪一步了、改事项（评论、重试、关闭、改类型、回答提问）、建 bot、换模型、加出口、连线、存密钥、
  给某个 bot 写自己的守则、配 GitLab 账号并拉取全部仓库——它先看面板现状，缺信息会问你，然后替你动手。对话记录存在面板那边（最近 60 条），刷新页面不会丢；
  「清空对话」一键清掉。推群和建合并请求这类对外动作，它会先把要发的东西复述一遍，等你明确同意才动手。

## 现在就能看的：演示模式

```bash
python3 plugins/hlj-team/dashboard.py --demo                        # http://127.0.0.1:9120
python3 plugins/hlj-team/dashboard.py --demo --port 9121            # 9120 被占用时换端口
python3 plugins/hlj-team/dashboard.py --demo --snapshot out.html    # 把演示页存成一个 HTML 文件
```

演示回放七件事项，内容都是编的：回复已推到群的使用咨询、修好了等你在 GitLab 建合并请求的排障、已写成 `spec.md` 的需求、定位员提问待答的、裁判失败的、进行中的、重复被取消的。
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
| 代码快照（可选） | 只读目录，用于代码级定位；没有时 Worker 只依据日志。可以在页面的「GitLab 账号」里配好账号后点「拉取全部仓库」拉下来 |
| 三个模型密钥 | bot 小队现在就要：`MINIMAX_API_KEY`（采集、Qwen）、`DASHSCOPE_API_KEY`（DS）、`ZHIPU_API_KEY`（GLM、GLM 5.4、Fixer）。仓库不带，`./init.sh` 会逐项问，或者在面板上点没密钥的卡片配置；都写进 `~/.hlj/.env` |
| AgentScope 查询密钥 | 排障必需。仓库不带，每台机器导入一次，见[日志查询密钥](#日志查询密钥) |

ZCode、Node、Codex 三行只有原来的流水线用得到；bot 小队直接调模型接口，不需要它们。

## 快速开始

只看页面不需要安装：`./start.sh` 就能起来。下面是让 bot 小队真的能查的完整步骤。

```bash
git clone https://github.com/Patrickgogogo123/hermes-hlj.git hermes-hlj
cd hermes-hlj

./install.sh                 # 探测本机路径和引擎，写入 ~/.hlj
./init.sh                    # 逐项问：六个 bot 的模型、三把模型密钥、SLS 查询密钥、数仓账号、代码目录，并把代码拉下来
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

- **主聊天和流程图左右并排**，打开面板就是各占一半：左边跟总控说话，右边看流程。中间那条竖线可以拖（也可用方向键微调），比例会记在本机；
  顶栏只有「并排」这一种排法。右栏放不下整张流程图时，它会等比缩小到刚好放下（最小一半，再窄才横向滚动）。
  点开一个事项时，详情落在右栏，主聊天一直在左边。
  流程图是自上而下的，五条横带从上到下是采集、定位、裁定、修复、出口：出厂时采集在上，Qwen、DS、GLM 三个定位员居中，
  GLM 5.4 裁定在下面，再往下是 Fixer 和三个出口（群消息、GitLab MR、spec.md），用波浪形管道串起来。
  每个节点写着它正在做什么——「正在回复」「等裁定」「已裁定」「正在改代码」，空闲时是它的职责。没有任何 bot 会显示成在等人回答。
  出口的卡片是虚线框，写着它接哪几类事项、配置好了没有（没配 `GITLAB_TOKEN` 或群机器人地址时显示「没配置」）。
- **流程图可以拖拽修改**：点「编辑流程」进入编辑模式。拖动卡片摆放；从一个卡片下面的圆点按住拖到另一张卡片上，就连一条线；
  点一条线选中后可以删，点一张卡片选中后可以改它的设置或者从流程里拿掉（bot 还留在库里）。「加节点」能把库里现成的 bot 放回图上，或者填一个新模型建一个。
  线只能往下走：采集 → 定位 → 裁定 → 修复 → 出口，定位可以再接定位，裁定可以再接裁定，只有裁定和修复能连到出口，出口后面不能再接，不能成圈。
  每个动作做完立刻保存，连不上的线会说明原因。出口也是节点：能拖、能拿掉、能再放回来，点开能改它接哪几类事项。
- **没密钥的卡片**显示「缺密钥」，点一下弹出配置窗口：可以先「验证」再「保存」。密钥写进 `.env`（权限 600），页面不显示也不记住这个值。
  密钥按服务商共用：Qwen 和采集一把，GLM 和 GLM 5.4 一把，窗口里会写清楚。
- **每个 bot 的设置**在抽屉右上角的齿轮里，分两页：**基本**是名字、角色、接哪几类事项、模型（厂商预设或手填）、密钥和人格（SOUL）；**高级**是发给模型的参数——推理力度、思考开关、最大输出 tokens、其它参数，可以一键恢复该角色的出厂参数。名字跟着模型走——把 `qwen` 的模型换成 `glm-5.3-flash`，它就叫「GLM 5.3 Flash」；
  自己起了名字就一直用那个。人格（SOUL）展开就能改，第一行是它的名字、跟着上面的名字走；「恢复自带的」回到仓库那一份。
- **头像是模型厂商的图标**：bot 跑哪家的模型，卡片上就是哪家的图标（MiniMax、DeepSeek、智谱……），换模型图标跟着换。
  自己放的图片（`bots/assets/<id>.svg` 或 `.png`）优先；模型的厂商认不出来时才用名字的首字母。
- **热门模型按厂商选**：设置窗口和新建窗口里有一排厂商图标，点哪家列出哪家的型号，标着这家在这台机器上有没有配密钥。
  点一个型号，服务商、模型 ID 和参数一起填好；之后手动改了模型 ID，参数就保持 bot 原来的不动。
- **点开一个 bot** 是右侧抽屉：它和别的 bot 说的话，按事项分段。每一轮一行状态：思考中、处理中、已工作多久；展开能看到这一轮调用了哪些工具。
  底部可以跟它说话，回车发送，它会真的去查。
- **主聊天**是一整页对话：上面是记录，下面是输入框（回车发送）。右上角两个按钮：「清空对话」清掉服务端记录；「GitLab 账号」打开账号窗口——
  地址是固定的，只显示不能改（要换地址就改本机 `.env` 里的 `HLJ_GITLAB_HOST`）；这里填令牌、选「本地保存位置」——可以直接写完整的路径，也可以点「浏览…」在面板列出的文件夹里点着走，选好「用这个文件夹」。
  令牌可以先「验证」（只问一次 GitLab 这个令牌能不能用，不落盘）再「保存」（只写进本机 `.env`，权限 600，页面不回显）；保存位置改了也是「保存」一下，写进 `HLJ_REPO_ROOT`，文件夹不存在会被建出来。
  然后点「拉取全部仓库」：它按这个令牌能看到的项目一页一页拉下来，逐个浅克隆到「本地保存位置」下的 `<组>/<仓库>`（默认 `$HLJ_HOME/repos`），窗口里每 2 秒刷新一次进度（已拉几个、正在拉哪个、失败的原因）。
  主聊天里也可以直接说「把代码快照放到 /某个/目录」，它用同一个工具改这个位置。
  令牌只通过一次性 askpass 脚本和环境变量交给 git，不进命令行、远端地址和日志。
- **配色有三档**：跟随系统、浅色、深色。右上角的按钮点一下换一档，选择记在本机；跟随系统时，系统换深浅页面跟着换。
- **左栏**是「事项」，按需要你、进行中、等待中、已计划分组。
- **事项视图**把一件事摊开：提问和截图、类型（送出去之前可以在这里改，改了流程按新类型接着走）、定位报告、裁定、修复（改了哪些文件、摘要）、
  出口的结果（合并请求的链接、`spec.md` 全文）、经过、评论。你可以评论、标记完成、取消；取消时正在为它干活的 bot 会停下来。
- 页面无构建、无 CDN，只用 Python 标准库；只绑 `127.0.0.1`，接口只接受面板页面自己发出的请求。窗口窄时左右两栏变成抽屉。

## 事项

bot 的工作都记在事项上。状态只有六种：已计划、进行中、等待中、需要你、已完成、已取消。

- **需要你**是唯一的暂停点：bot 的提问没答、推送或合并请求待确认，或者模型额度用完、出口没配置这类它自己解决不了的事。
  左栏「事项」旁的数字就是在等你的件数。
- 一件事上挂着它的经过：谁建的、交给了谁、谁交了报告、裁定是什么、修复没有、从哪个出口送出去、送成了没有。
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
│   ├── botflow.py          # 事项怎么往下走：派发、汇合、重试、从出口送出去
│   ├── botgraph.py         # 流程图的形状：节点、连线、出口，读、存、校验，派出去时给事项记一份
│   ├── bottools.py         # 定位、裁判和修复用的工具：查日志、查数仓、读代码、交报告、改工作副本、交修复
│   ├── botfix.py           # 修复用的工作副本：从代码快照开出一份，只在这份里读写，用完删掉
│   ├── botgitlab.py        # 和 GitLab 的来往：提交代码、开合并请求（只按变量名读令牌）
│   ├── botgit.py           # GitLab 账号与代码快照：账号状态、验证令牌、保存令牌和本地保存位置、列出文件夹给页面选、列出能看到的项目、把它们浅克隆到保存位置
│   ├── botassist.py        # 主聊天的总控：系统提示词、工具表、服务端的对话记录
│   ├── botmodel.py         # 调模型接口
│   ├── botkeys.py          # 密钥怎么写进 .env：原子替换，权限 600
│   ├── botmodels.py        # 模型的厂商：按模型认厂商、按厂商分的热门型号预设、每种角色的参数
│   ├── botlogos.py         # 各厂商的品牌图标（取自 Lobe Icons，MIT）
│   ├── botdemo.py          # 演示模式的数据
│   ├── bots/               # 六个 bot 的 SOUL.md，和读它们的 catalog.py
│   ├── launcher.py         # 原流水线：建任务、起进程、追问、停止
│   ├── runview.py          # 原流水线：每个 agent 走到哪一步
│   ├── store.py            # 原流水线的任务库
│   ├── bin/                # botrun.py（一个回合一个进程）、worker.py、supervisor.py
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
    ├── items/              # 每件事一个目录，截图留在这里；需求类事项的 spec.md 也写在这里
    ├── bots/               # 每个 bot 一个目录：bot.json；在页面上改过的人格 SOUL.md；assets/ 里放头像
    ├── workflow.json       # 流程图：节点、坐标、连线、版本号（在页面上改过才有）
    ├── assist-chat.json    # 主聊天的对话记录（最近 60 条，权限 600）
    ├── gitlab-account.json # GitLab 账号的缓存信息：地址、验证过的用户（没有令牌）
    ├── gitlab-pull.json    # 最近一次「拉取全部仓库」的进度
    ├── tasks.sqlite3       # 原流水线的任务库
    ├── work/fix/<编号>/    # 修复用的工作副本（合并请求建好后删掉）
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
| `MINIMAX_API_KEY` | 采集、Qwen 要用（出厂模型是 MiniMax） | MiniMax 的密钥 |
| `DASHSCOPE_API_KEY` | DS 要用 | 阿里云百炼的密钥（通义千问） |
| `ZHIPU_API_KEY` | GLM、GLM 5.4、Fixer 要用 | 智谱的密钥 |
| `MOONSHOT_API_KEY` | 换成 Kimi 的模型时要用 | Kimi（月之暗面）的密钥 |
| `DEEPSEEK_API_KEY` | 换成 DeepSeek 官方接口的模型时要用 | DeepSeek 的密钥，和上面引擎备用线路用的是同一个变量 |
| `OPENAI_API_KEY` | 换成 GPT 的模型时要用 | OpenAI 的密钥 |
| `ANTHROPIC_API_KEY` | 换成 Claude 的模型时要用 | Anthropic 的密钥（走它的 OpenAI 兼容地址） |
| `GEMINI_API_KEY` | 换成 Gemini 的模型时要用 | Google AI Studio 的密钥（走它的 OpenAI 兼容地址） |
| `XAI_API_KEY` | 换成 Grok 的模型时要用 | xAI 的密钥 |
| `HLJ_BOT_PUSH` | 否 | 往外送之前怎么确认：`ask`（默认，推群和建 MR 等你确认）、`auto`（直接送）、`off`（只记录不送）。`spec.md` 只写本机，不受它影响 |
| `HLJ_BOT_<ID>_MODEL` | 否 | 给某个 bot 换模型，例如 `HLJ_BOT_QWEN_MODEL` |
| `HLJ_FEEDBACK_WEBHOOK_URL` / `HLJ_DEEP_WEBHOOK_URL` | 用群消息出口时要有一个 | 两个群的机器人地址；出口默认用反馈群那个，可以在出口的设置里换成研发群 |
| `HLJ_REPO_ROOT` | 要修复就要 | 代码快照的目录，默认 `$HLJ_HOME/repos`；`./init.sh` 会问并把代码拉到这里，也可以在页面的「GitLab 账号」里选「本地保存位置」（或让主聊天改）。Fixer 的工作副本从这里的仓库开出，裁定里的 `repo` 写的就是这里面的「组/仓库」 |
| `GITLAB_TOKEN` | 用 GitLab MR 出口、或要拉代码快照时要 | GitLab 的个人访问令牌，要有 `api` 权限，并且看得到要提的仓库。只按变量名读，不进日志、记录和报错；
在出口的设置里粘贴保存、在主聊天的「GitLab 账号」里填，或直接写在这里。拉取全部仓库和上传（提交 + 合并请求）用的是同一把 |
| `HLJ_GITLAB_HOST` | 否 | GitLab 的地址，默认 `git.hunliji.com`（走 https）。页面的「GitLab 账号」里只显示它；要换就改这里 |
| `HLJ_GITLAB_API` | 否 | 一般留空。GitLab 不在标准端口、或者要走内网 http 时，写完整的接口地址（以 `/api/v4` 结尾） |

名字、头像、模型、服务商和模型参数可以在页面上每个 bot 的设置里改，也可以直接写 `$HLJ_HOME/hlj-team/bots/<id>/bot.json`；
在页面上新建的 bot 也存在这里，只有一份 `bot.json`。在页面上换模型时，`.env` 里同名的 `HLJ_BOT_<ID>_MODEL` 会被删掉，不然它会盖过页面上的选择。
头像图片放 `bots/assets/<id>.svg` 或 `.png`；没有就显示模型厂商的图标；厂商认不出来才用名字的首字母。
人格也能在页面上改：写在 `$HLJ_HOME/hlj-team/bots/<id>/SOUL.md`，盖过仓库里 `plugins/hlj-team/bots/<id>/SOUL.md` 那一份；在页面上清空它，就回到仓库自带的。
九家服务商的地址内置在 `launcher.DEFAULT_TRIAGE_PROVIDERS` 里，都走同一种 OpenAI 兼容的调用方式；别家或中转站在 `$HLJ_HOME/hlj-team/triage-providers.json` 里加。
热门型号的预设表在 `plugins/hlj-team/botmodels.py`，型号更新后改那里；厂商图标在 `plugins/hlj-team/botlogos.py`。
流程图的形状（哪些节点、坐标、谁连着谁）存在 `$HLJ_HOME/hlj-team/workflow.json`；没动过流程图就没有这个文件，用的是出厂的形状。
页面只说某把密钥有没有配上，从不显示它的值。缺什么，打开面板时顶栏会按变量名列出来。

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

**顶栏写着「六个 bot 都没有配置模型密钥」？**
点任意一张「缺密钥」的卡片配置，或者跑 `./init.sh`；也可以直接在 `~/.hlj/.env` 里写上三把密钥（见[配置](#配置)），刷新页面即可。
顶栏只说缺哪个变量名。流程图上有几个 bot，这句话就说几个。

**改了流程图，已经在路上的事项会按新图走吗？**
不会。每件事在派出去的时候记下当时的流程，之后按那一份走完；改图只影响之后新派的事。

**连线连不上？**
线只能往下走：采集 → 定位 → 裁定 → 修复 → 出口，定位可以再接定位，裁定可以再接裁定；只有裁定和修复能连到出口，出口后面不能再接；
不能连回自己，不能成圈，两个节点之间只能有一条线。在不能连的卡片上松手，页面会说原因。

**出口卡片上写着「没配置」？**
群消息出口缺群机器人地址（`HLJ_FEEDBACK_WEBHOOK_URL` 或 `HLJ_DEEP_WEBHOOK_URL`），GitLab MR 出口缺 `GITLAB_TOKEN`。
都写在 `~/.hlj/.env` 里，刷新页面即可；顶栏也会按变量名列出来。没配的出口在轮到它时会把事项交给你，并说明缺的是哪个变量。

**合并请求建好了，可是我不想要这个修复？**
在 GitLab 上关掉它就行。Fixer 的改动只提交到新分支 `hlj/fix-<编号>`，目标分支没动；分支在合并时自动删除。

**会把结论推到群里吗？**
使用咨询类的事项会：`HLJ_BOT_PUSH=ask`（默认）时给同事的回复停在「待确认」，你点「推送」才发到群机器人；
`auto` 是配好地址就直接发；`off` 是只记录不发。流程图上没有出口的老流程，仍然是两段稿子推两个群。

**想改 bot 的人格（SOUL.md）怎么做？**
两种办法。在页面上：点开这个 bot，右上角的齿轮，展开「它的人格」，改完点「保存人格」，它的下一轮就用新的；「恢复自带的」回到仓库那一份。
页面上改的存放在 `~/.hlj/hlj-team/bots/<id>/SOUL.md`，不会动仓库。想改所有安装的出厂版本，就改仓库里的 `plugins/hlj-team/bots/<id>/SOUL.md`。
第一行是它的名字，会跟着设置里的名字走。

**换了模型，卡片上的名字变了？**
名字跟着模型走：`qwen` 换成 `qwen3.8-flash` 就叫「Qwen 3.8 Flash」。想固定一个名字，在这个 bot 的设置里填上，自己起的永远优先。

**想先看看做出来是什么样？**
`python3 plugins/hlj-team/dashboard.py --demo --port 9121`。

**9120 端口被占用？**
旧的面板可能还在跑。`HLJ_PANEL_PORT=9121 ./start.sh`，或先停掉旧进程。`./status.sh` 会读取 `.env` 里的端口。

**没有代码快照会怎样？**
定位员只能靠日志和数据查，Fixer 没有地方改代码：排障类事项会停在你这里，说明裁定没有写 `repo` 或者快照里没有这个仓库。
把仓库快照放到 `$HLJ_HOME/repos` 或设置 `HLJ_REPO_ROOT` 即可。

**会把结论推到群里吗？**
会，但默认先等你确认：`HLJ_BOT_PUSH=ask`（默认）时两段稿子停在「待推送」，你点「推送」才发到两个群机器人。
两个群机器人的地址都配好、并把 `HLJ_BOT_PUSH` 改成 `auto` 之后才自动发；`off` 是只记录不推。

## 安全

- `.env`、任务库、`bots.sqlite3`、`worker-home`、`codex-home`、`zcode-data`、上传的截图权限均为 `600/700`，且被 `.gitignore` 排除。
- 面板只绑 `127.0.0.1`；写接口必须带面板页面自己的请求头且同源，别的网页打不到它。
- 模型密钥和 `GITLAB_TOKEN` 只以变量名出现在页面上。值不进任何接口、记录和日志，有测试盯着。
- 在页面上保存密钥和 `./init.sh` 写的是同一个 `.env`：同目录临时文件、创建即 600、写完一次性替换。
  「验证」只发一次一个 token 的请求，什么都不落盘。
- 流程图（`workflow.json`）和 bot 设置（`bot.json`）里没有密钥，只有模型 ID 和服务商的名字。
- 主聊天的对话记录（`assist-chat.json`）、GitLab 账号缓存（`gitlab-account.json`）和拉取进度（`gitlab-pull.json`）权限是 `600`，里面没有令牌。
- 拉仓库时令牌只经一次性 askpass 脚本（放在只属于这次拉取的临时目录里）和环境变量交给 git：不进命令行参数、不写进快照的远端地址、不进日志。
- 修复只改工作副本（`$HLJ_HOME/hlj-team/work/fix/<编号>/`），代码快照本身从不被改；工具只认副本里的相对路径，不碰 `.git`，不执行任何命令，不跑测试。
- `spec.md` 和在页面上改过的人格文件（`SOUL.md`）权限是 `600`，修复用的工作副本目录是 `700`。
- Worker 子进程只继承白名单环境变量（`GLM_API_KEY`、`HLJ_HPLUS_*`，以及只在内存里传递的日志查询密钥 `AGENT_SCOPE_SLS_API_KEY` 和数仓只读账号 `HLJ_DWS_*`，供 Worker 自查日志和查表用），不会拿到整份环境。
- 日志与报告在落盘前会脱敏手机号、身份证、token。
- 仓库里现在没有任何代码截屏或读聊天软件的窗口，读群这件事在仓库之外：巡检代理用 computer use 只认无影云这一个应用，
  从不碰桌面版的企业微信。采集 bot 只收下贴进聊天的字，自己不去碰任何窗口。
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

面板上各模型厂商的图标（`plugins/hlj-team/botlogos.py`）取自 [Lobe Icons](https://github.com/lobehub/lobe-icons)，MIT 许可，原文如下；
各家图标本身的权利归各家所有，这里只用来说明 bot 跑的是哪家的模型。

```
MIT License

Copyright (c) 2023 LobeHub

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

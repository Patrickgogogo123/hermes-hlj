# 原来的排障流水线

在 bot 小队之前，这个仓库是一条排障流水线：在本机面板里提问，ZCode / Codex 作为后台 Worker 排查，结论回到面板。
代码都还在——`launcher.py`、`bin/worker.py`、`bin/supervisor.py`、`store.py`、`triage.py`、`runview.py` 和它们的测试——
`/api/tasks*` 接口也保留；只是面板换成了 bot 小队，流水线在页面上不再有入口。这篇记下它怎么工作、怎么配置。

环境要求、安装步骤、日志查询密钥和数仓账号在 [README](../README.md)。

## 它做什么

```
POST /api/tasks（http://127.0.0.1:9120）
   │  提问、追问、附图
   ▼
任务库 ──► 启动器 ──► supervisor ──► 隔离 Worker（ZCode 优先，缺失时回退 Codex）
   ▲                                             ├─ 取证：只读 SLS 日志（经 AgentScope 网关）→ 数仓副本 → 代码快照检索
   │                                             ├─ 主分析：报告里给类别、原因、位置和 0～1 的置信度
   │                                             ├─ 校验：固定规则 + 标识符核对，不过就回同一会话修
   │                                             ├─ 三模型定位；独立复核（默认关）；复核置信度低时 MCode 重分析
   │                                             └─ 结案：结论写回任务记录
   └── 结论和各步产物留在任务目录：GET /api/tasks/<id> 读摘要
```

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
产物是任务目录里的 `provider-fallback.json`（从哪条线切到哪条）和 `provider-route.json`（最终产出结果的线路）。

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

没通过时把修改要求交回同一个会话修，最多 2 轮；仍不过，任务判失败，原因写进任务记录。
复核不过的第一轮，会先让同一个会话写一段不超过 150 字的反思（哪些结论缺证据、修正前先核实什么），修复要求连同这段反思一起发回；反思存在 `workdir/reflection.json`，`verification-attempts.json` 里也留了记录。

### 独立复核（默认关闭）

还有第三道可选的关：一个没参与分析的新会话，只拿到原始问题、证据和这份结果再审一遍。**默认关闭**，因为它没有在真实任务上跑过，也没有证据表明它拦下过错；泄密和危险建议已经由上面的固定规则负责。打开后每次任务要多花一轮模型调用。

| 配置 | 作用 |
|---|---|
| `HLJ_SUPERVISOR_MAX_ROUNDS` | 默认 `0`（关闭）。填 `1` 打开：复核不过时回原会话修 1 轮，仍不过就不当结论发布 |
| `HLJ_SUPERVISOR_STRICTNESS` | `lenient`（默认）只在结论与证据矛盾、答非所问、泄密、危险建议时报不过，并可把摘要改通顺（改写稿要重新过前两道检查才采用）；`strict` 按全部标准判，不改写 |

改 `$HLJ_HOME/.env` 里的值，下一次任务生效。打开后看任务目录里的 `verification-attempts.json` 和 `final-result.json`，再决定要不要换成 `strict`。

## 复核置信度低时：MCode 独立重分析

复核员的裁决里带一个 `confidence`（0 到 1）。低于阈值时，Worker 在结案前把这次任务交给 MiniMax MCode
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

这条流水线不判断一个问题是不是故障、使用咨询还是需求。这个判断以前由模型先做一次，测下来只有六成准，被误判成"使用咨询"的问题连日志都不会去查。现在：

- **原样交给 Worker**，请求里带上提问时间。类别由 Worker 查过日志和代码之后在报告里给出。
- **不反问**。以前会先问订单号、再问时间；122 条真实反馈里 122 条都会被问，而带了订单号的 9 条正确率反而低于没带的（3/9 对 65/108）。顾问的话里没有时间和单号时，Worker 用提问时间当锚点，在那个时间段里找报错。
- **任务类型只认人给的**：请求里的 `task_type`，或者问题开头的方括号前缀（`[咨询]` `[排障]` `[需求]`），不靠关键词猜。一句话里一个故障词都没有（"上班以后帮我弄到已推荐一下"）也照样排查。
- 想只要使用说明、不查日志：`task_type` 填 `consultation`，或在问题开头写 `[咨询]`；只要需求分析：`requirement`，或写 `[需求]`。
- **追问**接着原会话继续查。它需要任务已经结束、且留着可恢复的分析会话；追问会覆盖任务记录里上一轮的结论文字，过程记录还在。

## 排查这条流水线

**怎么确认切换真的发生了？**
Worker 任务目录里看 `provider-fallback.json`（从哪条线切到哪条）和 `provider-route.json`
（最终产出结果的线路）。

**ZCode 报 `write EPIPE`？**
指向中转站故障：服务端在接收大请求体时断开，不是 ZCode 自身崩溃。用 `curl` 直接打
`$HLJ_RELAY_BASE_URL/chat/completions` 复现，再查中转站进程和上游 key。

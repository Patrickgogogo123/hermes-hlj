---
name: hlj-sls-troubleshooting
description: Use when 排查婚礼纪 HLJ 生产问题（SLS 日志/订单/客资/收付款）.
---

# HLJ SLS 日志排查

## 服务名规则
team_dispatch 的 service 不是中文业务名，是 k8s 容器名/logstore 名，如 `hplus`（CRM 后端）、`hlj-merchant`（商家客资）、`c-data-statistics`（C端行为数仓查询）。
合法名可看仓库索引：`$HLJ_REPO_ROOT`（默认 `/opt/hlj/repos`；crm/hplus、交易财务/user-order、交易财务/finance-center 等，logstore 名≈仓库服务名）。
项目: `k8s-log-c4306dc59264e45148271b7545dd0d228`（cn-hangzhou）。
正式查询前先用 query-plan 校验路由，防止搜错库误判“没有日志”：
`POST /hms/agentScope/appApi/sls/logs/query-plan  {"environment":"prod","service":"<名>","keyword":"probe"}`
- plan.strategy=service-logstore 且 logstore==服务名 → 路由正确。
- plan.logstore=app-prod（strategy=shared-logstore-direct）→ 服务名不存在，被静默兜底到共享库；在 app-prod 搜 0 命中≠该服务没打日志，换正确服务名重查。
- 中文服务名一律 HTTP 500。
- dev-api 网关不路由内部 Feign：`/hms/<service>/cloudApi/**` 一律 404，别浪费时间试。

## 从截图/现象反查服务名
只拿到后台截图、不知道是哪个系统时，按序做：
1. 拿现象时间点（精确到秒）在 `app-prod` 共享库按业务词（线索/客资/活跃/Ingest…）搜前后几分钟窗口。
2. 从命中日志抄 Java 类名/特征字段名（JobHandler、param 类、表名）。
3. 用类名 grep `$HLJ_REPO_ROOT`（默认 `/opt/hlj/repos`） 定位服务仓库，再读该服务代码顺数据链路。
界面文案（列名、渠道标签）大多不在前端代码里，别从截图猜页面——日志里的类名是唯一可靠锚点。

## 时间锚定检索法（先定窗口再搜）
拿到问题先记三个时间：群里提问时刻 T_ask、截图显示的事件时刻 T_event、"今日"零点。窗口按此收窄，别上来就全天扫。
- T_ask 往前 5~60 分钟：提问者刚看过那个页面，服务端日志里就有产生截图数据的**那次查询**（真实参数+标识符+服务名）。先在这个窄窗口搜截图中可见的非打码标识（customerId/线索ID/昵称/时间串）定位系统，比翻仓库猜快得多。
- T_event 决定数据版本：明细是"行为小时+约1.5h"才同步（0点后的批次 0-9 点补同步）。T_ask 离 T_event 很近时明细可能还没同步，先查批次是否跑过，再下"丢数据"结论。
- 打码手机号按后缀扫必空（已验证）；要搜换非打码标识，窗口用小时级 from/to。SLS 单次 50 条，窄窗口多轮迭代优于一次大窗口。

## 当天故障时间线（排障必查）
判断"是不是发版/重启/故障造成的"，先查时间线再下结论：对涉及的服务各查一次当天的关键字 `JVM running for`（pod 启动行自带镜像版本），得到当天谁在几点发版/重启；一次 50 行上限，查满就按小时拆窗。镜像没变≠没有故障：同镜像的全量重建（全部 pod 同时重启）也是一次发布/安全整改。网关大量 503/504 指向某个下游时，那是链路断点，不是"与现象无关的局部错误"——沿下游继续查它自己的异常。

## Worker 故障绕过
Codex worker 处理大体积 SLS 响应（>200KB）时挂：SLS_BAD_RESPONSE「返回内容不是有效 JSON」。另一失败码 CODEX_EXIT_NONZERO：秒级退出（<5s）说明是 codex CLI/模型后端问题，与查询大小无关，重试大概率仍挂。两种情况都：直接 POST 网关自查（脚本模板见插件 skills/sls-log-query/scripts/agent_scope_sls_query.py）：

## Worker 挂了怎么把完整报告送到研发群
worker 的 deep-report 通道 = `hermes send --to wecom:<研发群chat_id> --file <报告路径> --json`（HERMES_HOME 指向容器数据卷，默认 `/opt/data`；chat_id 见派发参数 --deep-report-target）。worker 反复失败时：自查得到结论 → 写 markdown 报告 → 用该命令直发研发群 → 验证返回 JSON 的 success/message_id。work-root 下任务目录里有 sls-query-result.json/deep-report-delivery.json 可确认 worker 死在哪一步。

```python
POST https://dev-api.hunliji.com/hms/agentScope/appApi/sls/logs/query
{"environment":"prod","service":"hplus","keyword":"<userId或traceId>","minutes":N,"limit":50}
# 或 from/to（epoch 秒，北京时间=UTC+8；窗口上限 7 天）
```

日志格式：`reqRes` 行为 `耗时ms|请求JSON|响应JSON`；但 user-order 部分接口只落请求行——按 userId 关键字只命中请求，看响应/追订单生命周期改用订单号当 keyword。手机号一律打码且粒度不一：有的接口 mobileMask 形如 `1xx****xxxx`（3+4+4），有的（如 customer detail）把 mobile/registerMobile 整段打成 `***`，连尾号都没有。按手机号后缀搜日志必空；用户手打的半遮号码不匹配任何后端掩码格式，直接要 userId 或完整手机号；响应里是整段 `***` 时给不出号码，让用户拿客户ID/userId 在 CRM 档案页查。from/to 按「当前时刻」锚定：把 to 设成当天 23:59 会在日中调用时窗口超过 7 天上限直接报错。SLS 只能回溯 7 天。

## Worker 模型/effort 配置
worker 不是 OpenAI 模型：Codex CLI 只是壳，模型由 `$HERMES_HOME/hlj-team/codex-home/config.toml` 决定（容器内默认 `/opt/data/hlj-team/codex-home/config.toml`）（`model` + `model_reasoning_effort`）。改模型前先确认 slug 已在同目录 `models.json`（现有 glm-5.3 / glm-5.3-flash，effort 支持 low/high/max）。改动对下一次派发生效，在跑任务不受影响。被问 worker 用什么模型/effort 时读 config.toml，别凭 CLI 名字猜。

## 网关 query 接口的 trace_id 参数无效（2026-11-18 验证）
直接 POST `/hms/agentScope/appApi/sls/logs/query` 时，传 `trace_id` 字段会被网关忽略（仍返回全库随机日志）；按 trace 还原请求链要用 `keyword=<traceId>` 当全文关键字（traceId 是字段值，全文搜索能命中）。另外 keyword 与 trace_id 都缺省时网关直接 HTTP 500。reqRes 日志里没有 URI/方法名，按接口名（如 cancelOrder）搜全文是 0 命中是正常的——改搜请求体里的业务标识或异常文案。

## 数据级核对的路（2026-11-17 验证）
- managerApi 直调 dev-api 网关（如 `/hms/hplus/managerApi/customer/{id}`）无登录态一律返回 `{msg:"登录过期，请重新登录"}`；browser_vault 无存档登录时，数据级核对要么让用户 save_login 一次 CRM 登录，要么只能靠 7 天内 SLS reqRes 日志读接口出入参。
- beta-service（老云犀/推荐）的 SLS logstore 存在但 prod 基本无数据（keyword=INFO/分配 近 24h 0 命中）；老云犀侧事件别指望 SLS，走库表/数仓。app-prod 共享库里有个容器 `customer` 打【客资分配】客资策略执行错误 日志，是客资策略执行的信号源。
- SLS query 响应顶层是 `{plan, completed, count, logs[]}`，不是 `data.logs`——解析脚本按顶层取。
- 身份冲突业务定义（crm/user-crm/prd/喜橙-统一产品需求文档.md §1927）：同一手机号命中多个外部ID、或同一外部ID命中多个手机号 → 进待清洗+人工冲突队列，不自动覆盖归属（AC-ID-02）；人工处理台逐条处理（测试用例 P1-004）。
- 五城直客：beta-service FiveCityDirectRecommendFacadeImpl，Apollo 配置 cids=[110000,330100,310000,510100,440300]（北京/杭州/上海/成都/深圳）propertyIds=[2]婚策；流程里 customerId+leadId 成对出现，按 customerId 加 redisson 锁。「小四大」是老云犀类目（LittleMerchantType），特定城市+礼服/小四大非佣金商家进 AI 库的逻辑在 CustomerAllocateFacadeImpl（大部分已注释）。

## 客资"活跃"口径
商家客资列表的"活跃/今日共N次/活跃时间"= 用户在**婚礼纪App**内的行为，不是小红书站内动作。
客资表只有 last_active 时间戳，行为明细（页面/商家/秒级时间）只在数仓——后台足迹为空是没透出，不是丢数。
列表显示的活跃时间是跑批写库时刻，真实行为窗可能早 1~2 小时，按天查。
链路、行为类型枚举、同步时序与取数 SQL 见 references/customer-activity-trace.md。

## hplus 订单空排查路径
- 用户订单 tab: `/hms/hplus/managerApi/customer/orders?[userId,pageNum,pageSize]`
  返回 `directOrders`/`commissionOrders`/`customerAssociationStatus`(LINKED/UNLINKED/AMBIGUOUS)。
- 自营订单: Feign→user-order `GET /hms/userOrder/cloudApi/order/list?userId&platform=true`；SQL 口径 `user_order where user_id=? and deleted=0`。
- 佣金订单: `customer where user_id=? and deleted=0`（StoreCustomerAssociationDAO）；UNLINKED→customerId=null→佣金直接不查（设计如此，非唯一关联不猜测佣金客户）。
- 全链路为空+ES orderNum=0 ⇒ 数据问题（账号关联脱节），非接口故障。
- 已成交但 0 单且怀疑有单: 按疑似订单号在 user-order 日志搜支付请求行, `"buyer":"<userId>"` 即真实买家账号;
  签约 userId ≠ 买家 userId 很常见(案例 references/case-signer-is-not-the-buyer.md)。
- 找客户档案/入库信息: 按客户姓名 keyword 搜 hplus 日志, customer detail 响应含 客户id/userId/nick/
  inputTime(入库时间)/plannerName(归属策划)/city。用户说「系统里搜不到人」先分清线索列表 vs 客户档案——
  已从线索转正的客户不在线索列表, 按姓名在线索里搜空是正常的, 直接报客户id 让用户去档案页查。

## H+ 客资实时查询
涉及“客资在谁名下、负责人、归属顾问、归属城市、入库信息”的问题，优先查询 H+ 客户列表接口：
`GET https://admin.hunliji.com/hms/hplus/managerApi/customer/list?pageNum=1&pageSize=20&keyword=<关键词>&searchMode=FUZZY`。
返回行里的 `ownerName`、`salesList`、`storeName`、`registerCityName`、`customerId` 和 `userId` 是实时归属依据。
Worker 使用隔离环境中的 `hplus-query-result.json`，不读取或输出 Cookie、Authorization 或完整手机号。没有有效 H+ 登录态时，使用 SLS 和代码证据，并明确说明实时 H+ 数据未取得。

## 收付款-开户行校验失败
付款平台报「开户行不存在，请获取准确网点名称」⇒ 填写的支行名在联行号(CNAPS)网点库里不存在，
通常是录入名≠注册名或同名支行属于别家银行，不是平台故障。查证与修复步骤见
references/payment-branch-validation.md。

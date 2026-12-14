# 三模型并行定位、窗口读取与推送文案

这三件事都是**附加信号**。任何一步失败都只会变成一条带错误码的记录，
Worker 自己的结论照常发布；密钥只存在于内存里，不写进任何文件、日志或记录。

## 1. 三模型并行定位（triage）

Worker 的结论通过运行时校验后，三个来自不同厂商的便宜模型各自只读同一份
脱敏材料，独立指出最可能出错的代码位置：

| 角色 | 默认模型 | 平台（provider） | 参数 |
| --- | --- | --- | --- |
| 定位 A | deepseek-v4.1-flash-1017 | dashscope | enable_thinking + reasoning_effort=low |
| 定位 B | qwen3.8-flash | dashscope | enable_thinking |
| 定位 C | glm-5.3-flash | zhipu | enable_thinking + reasoning_effort=low |
| 裁定 | glm-5.4 | zhipu | enable_thinking + reasoning_effort=high |

选三家不同厂商是有意的：同源模型会漏掉同样的东西，合并它们的答案没有增量。

**模型与平台**

三个模型不一定在同一个平台上，所以每个模型都带一个 `provider` 别名，
由 `triage_providers` 决定它走哪个端点、用哪个环境变量里的密钥。
内置了 `dashscope`、`zhipu`、`minimax` 三个别名，可以改，也可以加新的。

写了 provider 的模型**只**走那个平台：别名不存在、或者那个变量里没有密钥，
它就只是不回答，不会被悄悄送到别的网关上。没写 provider 的模型才用
`triage_base_url` / `triage_auth_env` 这一组。

**采信规则**

1. 聚类：把「文件 + 符号」相同的候选合并，统计有几个模型指向它。
2. 确定性校验：候选文件是否真的存在于代码快照里；候选理由里引用的订单号、
   traceId、userId 是否真的出现在本次材料里。只读 Worker 无法跑复现用例，
   所以不假装能「执行验证」。
3. 全部回答的模型一致、或明显多数（2/3）一致，且该位置通过校验 → 直接采信，
   不调裁定模型。
4. 否则调一次裁定模型。裁定输入是匿名的候选字母，裁定模型不知道哪个模型说了什么；
   它可以回答「证据不足」，此时不下结论。
5. 只有不到两个模型给出候选时直接判 `insufficient`：一个模型的看法不构成独立信号。

结果写进任务目录的 `triage-result.json`，并作为一段明确标注「附加信号」的参考
交给独立复核。它**不改变** Worker 的结论。

## 2. 企业微信窗口读取（screen）

每次任务截一次企业微信窗口，由视觉模型读出窗口里可见的消息文字。截图只截一次，
写进一个 0700 的临时目录、读进内存后立即随目录删除，**不落盘**；只有读到的文字
写进 `wecom-window-text.md` 作为证据，并且同样过脱敏。

模型按顺序尝试：默认先 `MiniMax-M4@minimax`，读不出来（没密钥、余额不足、
接口报错、读出空内容）就依次试 `screen_fallback_models`，默认是
`glm-5.3-flash@zhipu`。第一个读成功的模型胜出，`screen-result.json` 里会记下
是哪个模型读的、以及前面哪些模型失败过。全部失败也只是少一条证据，不影响任务。

需要 macOS 的辅助功能（定位窗口）与屏幕录制权限。

## 3. 推送文案（publish）

裁定模型把反馈群摘要改写成同事之间说话的语气。改写稿必须通过与原始结果完全
相同的校验（格式、长度、不得出现 SLS/trace/代码路径、不得出现材料里没有的标识符、
不得比原文长太多）。任何一条不过，就推 Worker 自己的原文案。研发群报告不参与改写。

## 4. 报错机制

附加信号失败**不许悄悄过去**。任何一个模型没回答、额度没了、降级到下一个模型，
都要同时做到三件事：

1. **实时播报**：进度里直接说「哪个环节、哪个模型、什么原因」，降级时带一句
   「已降级到下一个模型」或「已自动切换到备用线路」。
2. **落一条结构化记录**：追加到任务目录的 `signal-errors.json`（环节、模型、
   错误码、人话原因、备注），模型名和备注同样过脱敏。
3. **进研发群报告**：任务结束时在研发群报告末尾追加「## 附加信号异常」小节，
   逐条列出。**不进反馈群摘要**：提问者看到的那段话不暴露内部细节。

覆盖的环节：三个定位模型、裁定模型、截屏与每个读不出图的模型、推送文案模型，
以及 Worker 自己的主线路（失败、重试、切备用线路、最终失败）。

**错误码跨厂商统一。** 各家对同一件事的叫法完全不同（没额度在一家是 402、
另一家是 429、第三家是 400），所以按错误正文和状态码归类成同一套码，
厂商原文一律不保留：

| 错误码 | 含义 |
| --- | --- |
| MODEL_NO_QUOTA | 额度不足 / 余额不足 / 欠费 |
| MODEL_NOT_ACTIVATED | 产品未开通 |
| MODEL_AUTH_FAILED | 密钥无效 |
| MODEL_RATE_LIMITED | 被限流 |
| MODEL_NOT_FOUND | 型号不存在 |
| MODEL_UPSTREAM_ERROR | 上游服务异常（5xx） |
| HTTP_<status> | 其它没归类的状态码 |
| TRIAGE_* / SCREEN_* / PUBLISH_* | 本地原因：没配端点、没密钥、超时、网络不通、截屏失败、改写稿被拒等 |

归类之后，「没额度 / 未开通」不再做无谓重试（重试也变不出额度）；
只有没归类的 400 才按老规矩去掉思考参数重试一次。网关自己返回的 HTML 错误页
不参与归类（页脚里出现 billing、quota 并不代表模型没额度）。

报错只增加可见性，**不改变结论**：附加信号失败照旧只影响那一条信号，
Worker 的结论照常发布。

## 配置

`config/config.yaml.tpl` 的 `worker:` 下（也可用环境变量覆盖）：

| 配置键 | 环境变量 | 默认 | 说明 |
| --- | --- | --- | --- |
| triage_mode | HLJ_TRIAGE_MODE | auto | off / auto / on；auto 表示有模型配好了端点和密钥才跑 |
| triage_providers | — | 内置三个别名 | 别名 → base_url + auth_env |
| triage_base_url | HLJ_TRIAGE_BASE_URL | https://dashscope.aliyuncs.com/compatible-mode/v1 | 只给没写 provider 的模型用；只接受 https，本机地址除外 |
| triage_auth_env | HLJ_TRIAGE_AUTH_ENV | DASHSCOPE_API_KEY | 同上，密钥变量名，值从 `$HERMES_HOME/.env` 读 |
| triage_workers | HLJ_TRIAGE_WORKERS | 空 | 留空用内置三家；多项用分号分隔，`模型@provider` 写在竖线前 |
| triage_judge_model | HLJ_TRIAGE_JUDGE_MODEL | 空 | 留空用 `glm-5.4@zhipu` |
| triage_timeout | HLJ_TRIAGE_TIMEOUT | 120 | 单次调用超时（秒），10–600 |
| screen_mode | HLJ_SCREEN_MODE | off | off / auto / on |
| screen_app | HLJ_SCREEN_APP | 空 | 留空为「企业微信」 |
| screen_model | HLJ_SCREEN_MODEL | 空 | 留空用 `MiniMax-M4@minimax` |
| screen_fallback_models | HLJ_SCREEN_FALLBACK_MODELS | 空 | 留空用 `glm-5.3-flash@zhipu`；写 `none` 关闭降级 |
| publish_mode | HLJ_PUBLISH_MODE | off | off / auto / on |
| publish_model | HLJ_PUBLISH_MODEL | 空 | 留空用裁定模型 `glm-5.4@zhipu` |

`auto` 一律是「有端点和密钥才跑」，`on` 是「一定要跑，但失败不影响任务」。
新增能力默认不会改变现有行为：triage 默认 auto（没密钥等于没开），screen 与
publish 默认 off。

## 记录文件

| 文件 | 内容 |
| --- | --- |
| triage-result.json | 各模型状态、候选聚类、校验结果、裁定结论 |
| screen-result.json | 窗口读取状态、读成功的模型、失败过的模型与错误码（不含截图） |
| wecom-window-text.md | 视觉模型读出的窗口文字（已脱敏） |
| publish-result.json | 改写是否被采用，未采用时的原因 |
| signal-errors.json | 本次所有附加信号与主线路的异常：环节、模型、错误码、原因、备注 |

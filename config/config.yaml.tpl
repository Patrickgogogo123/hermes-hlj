# Hermes Router / HLJ Worker 配置模板。
#
# install.sh 读取本模板，把 @...@ 占位符替换成本机探测到的路径后写入
# $HERMES_HOME/config.yaml。模板本身不含任何机器专属路径或密钥。
#
# Hermes 会对字符串值做 ${VAR} 展开，这些变量来自 $HERMES_HOME/.env
# （start.sh 会先加载）。@...@ 占位符由 scripts/setup_home.py 渲染。

model:
  # Router 自己使用的模型（不是 Worker 的模型）。
  provider: zai
  default: ${HLJ_ROUTER_MODEL}
  # OpenAI 兼容中转站，必须写到 /v1。
  base_url: ${HLJ_RELAY_BASE_URL}
  api_mode: chat_completions

# 主模型失败（429/5xx/401/空流等）时自动切到备用模型。
# 需要 $HERMES_HOME/.env 里有 DEEPSEEK_API_KEY。
fallback_providers:
  - provider: deepseek
    model: deepseek-chat

plugins:
  enabled:
    - wecom-platform
    - hlj-team
  entries:
    hlj-team:
      settings:
        worker:
          # Worker 使用的模型（ZCode / Codex 共用）。
          model: ${HLJ_WORKER_MODEL}
          # Worker 的主线路失败后自动切到 DeepSeek。
          fallback_base_url: https://api.deepseek.com/v1
          fallback_model: deepseek-chat
          fallback_auth_env: DEEPSEEK_API_KEY
          # 只读代码快照根目录，安装时探测；可用 HLJ_REPO_ROOT 覆盖。
          repository_root: @HLJ_REPO_ROOT@
          timeout_seconds: ${HLJ_WORKER_TIMEOUT}
          # 允许传给 Worker 子进程的认证变量；其余环境变量一律不继承。
          auth_env_vars: [GLM_API_KEY, DEEPSEEK_API_KEY, HLJ_HPLUS_COOKIE, HLJ_HPLUS_TOKEN]
          hplus_base_url: ${HLJ_HPLUS_BASE_URL}
          hplus_cookie_env: HLJ_HPLUS_COOKIE
          hplus_token_env: HLJ_HPLUS_TOKEN
          # 留空表示使用 PATH 中的 codex。
          codex_bin: @HLJ_CODEX_BIN@
          # 留空表示不使用 ZCode，Worker 自动回退到 Codex。
          zcode_bin: @HLJ_ZCODE_BIN@
          zcode_node_bin: @HLJ_ZCODE_NODE_BIN@
          zcode_data_dir: @HLJ_ZCODE_DATA_DIR@
          hermes_bin: @HLJ_HERMES_BIN@
          # 发送前的独立复核：一个没参与分析的新会话再审一遍结论。
          # 默认关闭（0）：它没有在真实任务上跑过，也没有证据表明它拦下过错；
          # 每次开启要多花一轮模型调用。泄密和危险建议由运行时校验里的固定规则拦。
          # 要打开就填 1：复核不过时回原会话修 1 轮，仍不过就不当结论发布。
          supervisor_max_rounds: 0
          # lenient：只在结论与证据矛盾、答非所问、泄密、危险建议时报不过，拿不准就放行，
          # 并顺手把反馈群摘要改通顺（改写稿仍要过运行时校验才采用）。
          # strict：按全部标准判，不改写。
          supervisor_strictness: lenient
          # 三模型并行定位：三家不同厂商的便宜模型各自只读材料、独立指出问题代码位置，
          # 不一致时由裁定模型兜底判一次。auto 表示配置了密钥才跑；off 完全关闭。
          # 结果只作为附加信号写进 triage-result.json，并作为复核参考，不改结论。
          triage_mode: auto
          # 三个模型可能分属不同平台，所以每个模型用自己的 provider 决定端点和密钥变量。
          # 密钥只写变量名，值放在 $HERMES_HOME/.env 里。内置这三个别名，可以改也可以加。
          triage_providers:
            dashscope:
              base_url: https://dashscope.aliyuncs.com/compatible-mode/v1
              auth_env: DASHSCOPE_API_KEY
            zhipu:
              base_url: https://open.bigmodel.cn/api/paas/v4
              auth_env: ZHIPU_API_KEY
            minimax:
              base_url: https://api.minimaxi.com/v1
              auth_env: MINIMAX_API_KEY
          # 只有没写 provider 的模型才会用这一组。
          triage_base_url: https://dashscope.aliyuncs.com/compatible-mode/v1
          triage_auth_env: DASHSCOPE_API_KEY
          # 留空使用内置三家：deepseek-v4.1-flash-1017@dashscope、qwen3.8-flash@dashscope、
          # glm-5.3-flash@zhipu。多个用分号分隔，provider 跟在 @ 后，参数跟在竖线后，例如：
          #   triage_workers: "deepseek-v4.1-flash-1017@dashscope|enable_thinking=true,reasoning_effort=low;glm-5.3-flash@zhipu"
          triage_workers: ""
          # 留空使用内置裁定模型 glm-5.4@zhipu（只在不一致或校验不过时兜底判一次）。
          triage_judge_model: ""
          triage_timeout: 120
          # 企业微信窗口截屏：视觉模型读出窗口里的文字，截图不落盘，只把文字写进证据。
          # off 关闭；auto 表示配置了端点和密钥才截；on 表示一定要截（失败也不影响任务）。
          screen_mode: off
          # 窗口所属应用名，留空默认「企业微信」。
          screen_app: ""
          # 留空使用内置 MiniMax-M4@minimax。
          screen_model: ""
          # 第一个模型读不出来时依次尝试；留空使用内置 glm-5.3-flash@zhipu，写 none 关闭降级。
          screen_fallback_models: ""
          # 推送文案：裁定模型把反馈群摘要改写得更像同事说话，改写稿必须过运行时校验，
          # 不过就推原文案。off 关闭；auto 表示配置了端点和密钥才改写。
          publish_mode: off
          # 留空使用裁定模型 glm-5.4@zhipu。
          publish_model: ""
        response_policy:
          @HLJ_INCLUDE response_policy@

platform_toolsets:
  wecom: [hlj_team, clarify, file, stt, vision]
  wecom_callback: [hermes-wecom-callback, hlj_team]

terminal:
  backend: local

gateway:
  service_install_choice: install

# 容器内默认关闭审批交互，与生产行为一致。
approvals:
  mode: "off"

command_allowlist:
  - execute_code

# 内置 dashboard 的 Basic Auth。留空则不启用；口令永远不要写进模板。
dashboard:
  basic_auth:
    username: ${HLJ_DASHBOARD_USER}
    password_hash: ${HLJ_DASHBOARD_PASSWORD_HASH}
    secret: ${HLJ_DASHBOARD_SECRET}

platforms:
  wecom:
    enabled: true
    home_channel:
      @HLJ_INCLUDE home_channel@

telemetry:
  shared_metrics:
    enabled: false
    send: false
    offer_version: 2

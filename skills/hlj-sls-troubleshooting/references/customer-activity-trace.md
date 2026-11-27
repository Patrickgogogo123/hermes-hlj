# 客资活跃足迹排查（商家客资 customer_information）

## 数据链路
App 行为埋点 → Doris 实时表 `dwd_user_demand_preference_behavior_di_rt`
→ `c-data-statistics` 按小时供数（SLS reqRes 只回 userIds 列表，无明细）
→ `hlj-merchant` SyncDemandPreferenceJob / MQ(DemandPreferenceSyncBatchListener) 逐用户同步
→ ProcessUserActivityTaskJob 点亮 `customer_information.last_active`（写跑批时刻，非真实行为时刻）。

## 关键口径
- 行为类型 behaviorType: 1表单报价 2建联内容 3收藏内容 4浏览频道页 5浏览榜单 6浏览商家/子页面/详情页 7表单婚礼信息填写 8主动电话联系店铺 9婚宴频道列表筛选 10商家主页点击特色服务区域。
- 仅 婚礼策划/婚纱摄影/婚宴酒店/目的地婚礼 四类目行为算活跃（SUPPORTED_PROPERTY_IDS 白名单，hlj-merchant CustomerUserDemandPreferenceServiceImpl）。
- 活跃只对绑定 userId 的客资生效（customer_information.user_id）。
- 行为小时 N 约在 N+1.5h 同步（如 16:30 同步 15 点批次）；当天 0 点起的缺失批次由 0-9 点补同步兜底。
- 数仓明细字段: userId/behaviorTime/pagenameCn/behaviorType/merchantName/dataType/dataId/deviceType/appVersion/appName。

## 查足迹步骤
1. 拿 userId：客资表 `customer_information.user_id`（按完整手机号查）；SLS 全打码，按手机号后缀搜日志无效。
2. 数仓查明细（唯一途径，任何服务日志都没有）：
```sql
SELECT behavior_time, behavior_type_desc, pagename_cn, merchant_name,
       data_type, data_id, device_type, app_version, app_name
FROM dwd_user_demand_preference_behavior_di_rt
WHERE thedate='<yyyy-MM-dd>' AND user_id=<userId>;
```
3. 列表显示的活跃时间≠真实行为时间（可能是跑批写库时刻）：按天取数再对时间窗。

## 相关排查经验
- 客资来源字典：hlj-merchant 仓库 `customer-information-kind-biz-source-dictionary.md`（kind×bizSourceType，45=小红书分配）。
- 找某列表字段的数据源：从前端仓库 grep 列标题字符串；本地 checkout 没有该字符串说明仓库落后于生产，别继续猜页面，直接转到日志/链路反查——从落库字段名 grep 实体→job→MQ listener→上游服务最有效。
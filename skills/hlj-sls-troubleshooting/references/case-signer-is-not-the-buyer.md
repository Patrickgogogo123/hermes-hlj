# 案例: 客户 [C2]（客户乙, userId [U2]）订单不可见 (2026-11-16)

现象: CRM 客户 [C2]（客户乙, B类, 已成交DEAL）用户订单 tab 自营 0/佣金 0, customerAssociationStatus=UNLINKED。

定位: 订单其实存在——订单号 [O1] 于 11-12 由 C 端签约支付(user_order 生命周期日志完整:
11:51 实名签约 name=客户乙 userId=[U2] 人脸+身份证, 12:14:51 微信支付成功 payNotify),
但支付请求日志 `"buyer":"[U3]"` 表明订单买家是另一个注册账号 [U3];
履约单创建参数亦为 customerId=[C2] + userId=[U3]。
按 [U2] 查 user_order(user_id=[U2], deleted=0) 自然为空 → 档案 0 单。
[U3] 同门店客户列表里存在(疑似同一客户另一账号/家属账号)。

结论: 非接口故障, 是档案关联账号≠实际下单账号。修复: 核对 [U3] 是否为客户乙本人(手机号反查
user_order.order_mobile), 确认后把 customer [C2] 的 user_id 关联切到 [U3](UNLINKED→LINKED)。

## 方法论: 已成交但 0 订单, 先找订单真实买家
1. 全链路(customer/orders→user-order list)为空 ≠ 没有订单。先拿到疑似订单号(ES/relatedOrderNos 批量查询可证订单存活)。
2. 在 user-order 日志按订单号搜支付请求行, `"buyer":"<userId>"` 字段即真实买家账号(另一案例中 buyer 与档案一致, 可作对照)。
3. 签约流(userId=[U2])只证明谁签的约, 不代表谁下的单——两者账号可能不同。
4. 订单号前缀 C{area:4}{store:4}{rand:6}: 前缀里的门店码不同即分属不同门店, 先核对门店码再怀疑串单。

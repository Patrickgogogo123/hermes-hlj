# 案例: 用户 [U4] 订单不可见 (2026-11-15)

现象: CRM 客户 [C3]（客户丙, 已成交DEAL, D类）用户订单 tab 自营 0/佣金 0。

定位: 接口成功无报错; user_order 无 user_id=[U4] 且 deleted=0 的行; customer 表无该 user_id 关联(UNLINKED);
需求/推荐/走访(BetaServiceClient)全空; ES orderNum=0; 7 天内 6 次查询均如此。同列表其他 18/20 用户有单(排除系统性)。

结论: 档案挂的是空壳注册账号, 真实成交应在另一 userId 名下或从未线上落单。修复需核对真实下单手机号
反查 user_order.order_mobile, 或补 customer.user_id 关联(UNLINKED→LINKED 后佣金订单自动可见)。

---
name: hlj-db-query
description: Read-only lookup in the data warehouse copy of the HLJ business databases (customer, order, payment, merchant tables), for whether a record exists and what its status, owner and history were.
---

# HLJ 数仓查表（只读）

通过数仓的只读账号查业务库的**副本表**。副本每天凌晨同步一次：**只能看到昨天及更早的数据，今天发生的查不到**；"数仓里没有"不等于"没有入库"。

## 什么时候用

- 要确认某个客户/客资、订单、付款单、合同、商家在库里的状态、归属人、是否存在，或它的流转历史；
- 日志里的线索需要用库里的记录核对（某条记录当时是什么状态、属于谁）。

不要用它判断"刚刚/今天"的实时状态：这类问题以日志为准，并在报告里写明"数仓数据未同步到今天"。

## 怎么用

连接信息在环境变量里，脚本自己读取。不要把环境变量的值打印出来或写进报告。

1. 找表（先看业务库别名，再按关键词缩小）：
   `python3 skills/hlj-db-query/scripts/dws_query.py tables --db beta --like customer%`
2. 看字段和注释：
   `python3 skills/hlj-db-query/scripts/dws_query.py schema emr_dlf.hlj_ods.hlj_sale_center_statistics__beta__customer`
3. 查询（一条 SELECT，表名写全）：
   `python3 skills/hlj-db-query/scripts/dws_query.py query --sql "SELECT id, planner_id, status, updated_at FROM emr_dlf.hlj_ods.hlj_sale_center_statistics__beta__customer WHERE id = 123 LIMIT 5"`

常用业务库别名：`beta`（顾问工作台/客资）、`user_order`、`order_center`、`finance`、`pay_center`、`merchant`、`recommend`、`pi_xiu`、`wedding`。

## 脚本强制的限制

- 只放行单条 `SELECT`（或 `WITH … SELECT`）；改数据、建表、多条语句一律拒绝，不会发到数仓；
- 只能查 `emr_dlf` 下的副本表，引用列要写「别名.列名」；
- 每次最多 200 行、单条 30 秒；不写 LIMIT 会自动加；输出太大会被截断；
- 每个任务最多 25 次调用，用完就只能用已有结果作答；
- 输出里的手机号、身份证、令牌已打码，报告里保持打码。

## 读结果时注意

- 每次结果开头列出所用表的「数据截至」时间，引用数据时要带上它；
- 按主键、单号、明确的业务键去查，不要无条件扫大表；
- 表里的时间列命名不统一（`updated_at` / `db_updated_at` / `update_time`…），先看 `schema` 再写条件。

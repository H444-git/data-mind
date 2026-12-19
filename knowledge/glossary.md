# 业务口径

业务术语的统一定义。写 SQL 前如果拿不准，按这里为准。

## 销售额 / GMV

已支付订单的商品成交金额之和：

```sql
SUM(order_items.quantity * order_items.unit_price)
```

并且只统计 `orders.status = 'paid'` 的订单。

## 客单价

销售额除以已支付订单数，订单要按 `orders.id` 去重：

```sql
SUM(order_items.quantity * order_items.unit_price) / COUNT(DISTINCT orders.id)
```

只统计已支付订单。

## 订单数

默认指已支付订单数：`COUNT(DISTINCT orders.id)`，条件 `status = 'paid'`。

## 退款率（整体）

退款订单数占全部订单数的比例：

```sql
SUM(CASE WHEN status = 'refunded' THEN 1 ELSE 0 END) * 100.0 / COUNT(*)
```

分母是全部订单，包含已支付、已退款、已取消。

## 品类退款率（各品类退款率排名）

某品类退款订单数 ÷ 该品类已支付和已退款订单数 × 100%，按订单去重，同一订单只计一次：

```sql
COUNT(DISTINCT CASE WHEN o.status = 'refunded' THEN o.id END) * 100.0
/ COUNT(DISTINCT CASE WHEN o.status IN ('paid', 'refunded') THEN o.id END)
```

按品类分组，保留两位小数；退款率相同时按品类名升序。

## 环比

本月指标相对上月指标的变化率：

```text
(本月 - 上月) / 上月 * 100%
```

月份用 `substr(order_date, 1, 7)` 表示。上月没有数据时，不要计算环比。

## 上个月

以 `orders` 表中 `MAX(order_date)` 所在的月份为准，不是系统当前月份。

## 销量

商品卖出的件数：`SUM(order_items.quantity)`，默认只统计已支付订单。

## 利润

已支付订单的成交金额减去商品成本：

```sql
SUM((order_items.unit_price - products.cost) * order_items.quantity)
```

只统计 `orders.status = 'paid'` 的订单。

## 毛利率

利润占销售额的比例，只统计已支付订单：

```text
(销售额 - 商品成本) / 销售额 × 100%
```

等价写法是 `SUM((unit_price - products.cost) * quantity) / SUM(unit_price * quantity) * 100%`。比较多个品类的毛利率时，按 `ROUND(..., 2)` 后的数值排序。

## 复购用户 / 复购率

在指定统计周期内，已支付订单数不少于 2 笔的用户为复购用户。复购率定义为：

```text
复购用户数 ÷ 该周期内至少有 1 笔已支付订单的用户数 × 100%
```

分子和分母都以用户去重，只统计 `orders.status = 'paid'` 的订单。

## 品类

商品所属分类，来自 `categories` 表，通过 `products.category_id` 关联。

## 地区

用户所在大区，来自 `regions` 表，通过 `users.region_id` 关联。

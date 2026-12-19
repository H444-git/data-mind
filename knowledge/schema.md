# 数据库结构说明

这套数据是一个电商订单库，共 6 张表。

## regions 地区表

- `id`：地区 ID
- `name`：地区名，例如 华东、华北、华南、西南、华中、东北、西北

## categories 商品品类表

- `id`：品类 ID
- `name`：品类名，例如 数码、服饰、食品、家居、美妆、运动、图书、母婴

## products 商品表

- `id`：商品 ID
- `name`：商品名称
- `category_id`：所属品类，关联 `categories.id`
- `price`：商品售价
- `cost`：商品成本

## users 用户表

- `id`：用户 ID
- `name`：用户姓名
- `gender`：性别，取值 男 / 女
- `age`：年龄
- `region_id`：所在地区，关联 `regions.id`
- `registered_at`：注册日期，格式 YYYY-MM-DD

## orders 订单主表

- `id`：订单 ID
- `user_id`：下单用户，关联 `users.id`
- `order_date`：下单日期，格式 YYYY-MM-DD
- `status`：订单状态，取值：
  - `paid`：已支付
  - `refunded`：已退款
  - `cancelled`：已取消

## order_items 订单明细表

一行代表订单中的一个商品。

- `id`：明细 ID
- `order_id`：所属订单，关联 `orders.id`
- `product_id`：商品，关联 `products.id`
- `quantity`：购买数量
- `unit_price`：成交单价

## 表关系

- `users.region_id` → `regions.id`
- `products.category_id` → `categories.id`
- `orders.user_id` → `users.id`
- `order_items.order_id` → `orders.id`
- `order_items.product_id` → `products.id`

## 查询约定

- 金额一律用 `order_items.quantity * order_items.unit_price` 计算。
- 经营指标默认只统计 `orders.status = 'paid'` 的订单。
- 按月聚合用 `substr(order_date, 1, 7)`，得到 `YYYY-MM`。
- 用户说“上个月”时，以 `orders` 表 `MAX(order_date)` 所在月份为准，不要用系统当前日期。
- 品类名从 `categories.name` 取，地区名从 `regions.name` 取。

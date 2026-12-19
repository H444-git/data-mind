# 自然语言转 SQL 示例

这些示例展示常见问法对应的 SQL 写法。Agent 可以参考，但要根据用户问题调整字段和条件。

## 上个月各品类销售额排名

```sql
SELECT c.name AS category,
       ROUND(SUM(oi.quantity * oi.unit_price), 2) AS sales
FROM orders o
JOIN order_items oi ON oi.order_id = o.id
JOIN products p ON p.id = oi.product_id
JOIN categories c ON c.id = p.category_id
WHERE o.status = 'paid'
  AND substr(o.order_date, 1, 7) = (SELECT substr(MAX(order_date), 1, 7) FROM orders)
GROUP BY c.name
ORDER BY sales DESC;
```

## 客单价最高的品类

```sql
SELECT c.name AS category,
       ROUND(SUM(oi.quantity * oi.unit_price) / COUNT(DISTINCT o.id), 2) AS avg_order_value
FROM orders o
JOIN order_items oi ON oi.order_id = o.id
JOIN products p ON p.id = oi.product_id
JOIN categories c ON c.id = p.category_id
WHERE o.status = 'paid'
GROUP BY c.name
ORDER BY avg_order_value DESC
LIMIT 1;
```

## 2026 年每个月的销售额趋势

```sql
SELECT substr(o.order_date, 1, 7) AS month,
       ROUND(SUM(oi.quantity * oi.unit_price), 2) AS sales
FROM orders o
JOIN order_items oi ON oi.order_id = o.id
WHERE o.status = 'paid'
  AND o.order_date LIKE '2026-%'
GROUP BY month
ORDER BY month;
```

## 整体退款率

```sql
SELECT ROUND(
         100.0 * SUM(CASE WHEN status = 'refunded' THEN 1 ELSE 0 END) / COUNT(*),
         2
       ) AS refund_rate
FROM orders;
```

## 各品类退款率排名（按订单去重）

```sql
SELECT c.name AS category,
       ROUND(COUNT(DISTINCT CASE WHEN o.status = 'refunded' THEN o.id END) * 100.0
             / COUNT(DISTINCT CASE WHEN o.status IN ('paid', 'refunded') THEN o.id END), 2) AS refund_rate
FROM categories c
JOIN products p ON c.id = p.category_id
JOIN order_items oi ON p.id = oi.product_id
JOIN orders o ON oi.order_id = o.id
WHERE o.status IN ('paid', 'refunded')
GROUP BY c.name
ORDER BY refund_rate DESC, c.name ASC;
```

## 男性和女性用户各有多少人

```sql
SELECT gender, COUNT(*) AS cnt
FROM users
GROUP BY gender;
```

## 用户数最多的地区

```sql
SELECT r.name AS region, COUNT(*) AS cnt
FROM users u
JOIN regions r ON r.id = u.region_id
GROUP BY r.name
ORDER BY cnt DESC
LIMIT 1;
```

## 各品类销量排名

```sql
SELECT c.name AS category,
       SUM(oi.quantity) AS qty
FROM orders o
JOIN order_items oi ON oi.order_id = o.id
JOIN products p ON p.id = oi.product_id
JOIN categories c ON c.id = p.category_id
WHERE o.status = 'paid'
GROUP BY c.name
ORDER BY qty DESC;
```

## 价格最高的商品属于哪个品类

```sql
SELECT c.name AS category
FROM products p
JOIN categories c ON c.id = p.category_id
ORDER BY p.price DESC
LIMIT 1;
```

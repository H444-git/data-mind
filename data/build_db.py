"""生成演示用的电商 SQLite 数据库。

运行方式（在项目根目录）：
    python data/build_db.py

固定随机种子，重复运行结果一致。生成 6 张表：
regions / categories / products / users / orders / order_items
"""

import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

# Windows 终端默认 GBK，强制 UTF-8，避免中文输出乱码
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "ecommerce.db"

random.seed(42)

REGIONS = ["华东", "华北", "华南", "西南", "华中", "东北", "西北"]

# 品类 -> 商品名
CATEGORIES = {
    "数码": ["无线耳机", "机械键盘", "移动电源", "智能手表", "蓝牙音箱", "平板电脑"],
    "服饰": ["纯棉T恤", "牛仔裤", "运动外套", "帆布鞋", "针织衫", "羽绒服"],
    "食品": ["坚果礼盒", "咖啡豆", "有机牛奶", "巧克力", "茶叶", "自热火锅"],
    "家居": ["乳胶枕", "收纳箱", "香薰机", "四件套", "台灯", "懒人沙发"],
    "美妆": ["保湿面霜", "口红", "防晒霜", "精华液", "洁面乳", "面膜"],
    "运动": ["瑜伽垫", "跳绳", "哑铃", "跑步鞋", "运动水壶", "护膝"],
    "图书": ["Python编程", "数据结构", "人工智能导论", "经济学原理", "心理学入门", "小说合集"],
    "母婴": ["纸尿裤", "婴儿奶粉", "儿童绘本", "积木玩具", "婴儿推车", "辅食机"],
}

# 品类价格区间（元）
PRICE_RANGES = {
    "数码": (99, 3999),
    "服饰": (39, 899),
    "食品": (19, 299),
    "家居": (29, 699),
    "美妆": (29, 599),
    "运动": (19, 899),
    "图书": (19, 129),
    "母婴": (29, 999),
}

SURNAMES = list("赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜")
GIVEN_NAMES = [
    "伟", "芳", "娜", "敏", "静", "磊", "洋", "勇", "艳", "杰",
    "娟", "涛", "明", "超", "秀英", "霞", "平", "刚", "桂英", "文",
]

START_DATE = date(2025, 12, 1)
END_DATE = date(2026, 11, 30)


def rand_name() -> str:
    return random.choice(SURNAMES) + random.choice(GIVEN_NAMES)


def rand_date(start: date, end: date) -> str:
    delta = (end - start).days
    return (start + timedelta(days=random.randint(0, delta))).isoformat()


def build() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE regions (
            id   INTEGER PRIMARY KEY,
            name TEXT NOT NULL
        );

        CREATE TABLE categories (
            id   INTEGER PRIMARY KEY,
            name TEXT NOT NULL
        );

        CREATE TABLE products (
            id          INTEGER PRIMARY KEY,
            name        TEXT NOT NULL,
            category_id INTEGER NOT NULL REFERENCES categories(id),
            price       REAL NOT NULL,
            cost        REAL NOT NULL
        );

        CREATE TABLE users (
            id            INTEGER PRIMARY KEY,
            name          TEXT NOT NULL,
            gender        TEXT NOT NULL,
            age           INTEGER NOT NULL,
            region_id     INTEGER NOT NULL REFERENCES regions(id),
            registered_at TEXT NOT NULL
        );

        CREATE TABLE orders (
            id         INTEGER PRIMARY KEY,
            user_id    INTEGER NOT NULL REFERENCES users(id),
            order_date TEXT NOT NULL,
            status     TEXT NOT NULL
        );

        CREATE TABLE order_items (
            id         INTEGER PRIMARY KEY,
            order_id   INTEGER NOT NULL REFERENCES orders(id),
            product_id INTEGER NOT NULL REFERENCES products(id),
            quantity   INTEGER NOT NULL,
            unit_price REAL NOT NULL
        );
        """
    )

    # 地区
    cur.executemany(
        "INSERT INTO regions (id, name) VALUES (?, ?)",
        [(i + 1, name) for i, name in enumerate(REGIONS)],
    )

    # 品类
    cur.executemany(
        "INSERT INTO categories (id, name) VALUES (?, ?)",
        [(i + 1, name) for i, name in enumerate(CATEGORIES)],
    )

    # 商品
    products = []
    pid = 1
    for cid, (cname, names) in enumerate(CATEGORIES.items(), start=1):
        low, high = PRICE_RANGES[cname]
        for pname in names:
            price = float(random.randint(low, high))
            cost = round(price * random.uniform(0.45, 0.7), 2)
            products.append((pid, pname, cid, price, cost))
            pid += 1
    cur.executemany(
        "INSERT INTO products (id, name, category_id, price, cost) VALUES (?, ?, ?, ?, ?)",
        products,
    )

    # 用户
    users = []
    for uid in range(1, 301):
        users.append(
            (
                uid,
                rand_name(),
                random.choice(["男", "女"]),
                random.randint(18, 55),
                random.randint(1, len(REGIONS)),
                rand_date(date(2024, 1, 1), date(2026, 10, 31)),
            )
        )
    cur.executemany(
        "INSERT INTO users (id, name, gender, age, region_id, registered_at) VALUES (?, ?, ?, ?, ?, ?)",
        users,
    )

    # 订单 + 订单明细
    orders = []
    items = []
    item_id = 1
    product_ids = [p[0] for p in products]
    product_price = {p[0]: p[3] for p in products}

    for oid in range(1, 6001):
        orders.append(
            (
                oid,
                random.randint(1, 300),
                rand_date(START_DATE, END_DATE),
                random.choices(
                    ["paid", "refunded", "cancelled"],
                    weights=[0.88, 0.07, 0.05],
                    k=1,
                )[0],
            )
        )
        for pid_ in random.sample(product_ids, k=random.randint(1, 4)):
            qty = random.randint(1, 3)
            unit_price = round(product_price[pid_] * random.uniform(0.8, 1.0), 2)
            items.append((item_id, oid, pid_, qty, unit_price))
            item_id += 1

    cur.executemany(
        "INSERT INTO orders (id, user_id, order_date, status) VALUES (?, ?, ?, ?)",
        orders,
    )
    cur.executemany(
        "INSERT INTO order_items (id, order_id, product_id, quantity, unit_price) VALUES (?, ?, ?, ?, ?)",
        items,
    )

    # 索引（演示查询性能）
    cur.executescript(
        """
        CREATE INDEX idx_orders_date   ON orders(order_date);
        CREATE INDEX idx_orders_status ON orders(status);
        CREATE INDEX idx_orders_user   ON orders(user_id);
        CREATE INDEX idx_items_order   ON order_items(order_id);
        CREATE INDEX idx_items_product ON order_items(product_id);
        """
    )

    conn.commit()

    print(f"数据库已生成：{DB_PATH}")
    print(f"时间范围：{START_DATE} ~ {END_DATE}")
    for table in ["regions", "categories", "products", "users", "orders", "order_items"]:
        count = cur.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        print(f"  {table:<12} {count:>8} 行")

    conn.close()


if __name__ == "__main__":
    build()

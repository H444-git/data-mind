"""数据库访问层：只读连接、SQL 安全校验、表结构自省。

安全策略：
1. 用 SQLite URI 的 mode=ro 打开只读连接；
2. 用 authorizer 只放行 SELECT / READ / FUNCTION，写操作一律拒绝；
3. 用 progress handler 给查询加超时，防止慢查询拖死服务。
"""

import re
import sqlite3

from src.config import DB_PATH, MAX_ROWS
from src.schema_search import get_schema_retriever

# 查询超时：SQLite 虚拟机指令数上限，约等于几秒
_MAX_VM_STEPS = 5_000_000

# 表的业务说明，给 Agent 和 search_schema 用
TABLE_DESCRIPTIONS = {
    "regions": "地区表。字段：id (主键), name (地区名，如'华东','西北')",
    "categories": "商品品类表。字段：id (主键), name (品类名，如'数码','服饰')",
    "products": "商品表。字段：id (主键), name (商品名), category_id (关联categories.id), price (售价), cost (成本)",
    "users": "用户表。字段：id (主键), name (姓名), gender (性别), age (年龄), region_id (关联regions.id), registered_at (注册时间)",
    "orders": "订单主表。字段：id (主键), user_id (关联users.id), order_date (订单时间), status (状态: paid已支付/refunded已退款/cancelled已取消)",
    "order_items": "订单明细表。字段：id (主键), order_id (关联orders.id), product_id (关联products.id), quantity (数量), unit_price (成交单价)",
}

_ALLOWED_ACTIONS = {
    getattr(sqlite3, name, -1)
    for name in ("SQLITE_SELECT", "SQLITE_READ", "SQLITE_FUNCTION", "SQLITE_RECURSIVE")
}

_DENIED_FUNCTIONS = {
    "load_extension",
    "randomblob",
    "zeroblob",
    "writefile",
    "readfile",
}


def _authorizer(action, arg1, arg2, db_name, trigger_name):
    """只允许读操作，并拦截可用于放大资源或读写文件的函数。"""
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in _DENIED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def _abort_slow_query():
    return 1  # 非 0 表示中断当前查询


def connect(readonly: bool = True) -> sqlite3.Connection:
    if readonly:
        conn = sqlite3.connect(
            f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False, timeout=5
        )
    else:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def execute_sql(sql: str) -> dict:
    """执行一条只读 SQL，返回列名和行数据；出错时返回 {"error": ...}。"""
    sql = (sql or "").strip().rstrip(";").strip()
    if not sql:
        return {"error": "SQL 不能为空"}

    conn = None
    try:
        conn = connect()
        conn.set_authorizer(_authorizer)
        conn.set_progress_handler(_abort_slow_query, _MAX_VM_STEPS)
        cur = conn.execute(sql)
        columns = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchmany(MAX_ROWS + 1)
        truncated = len(rows) > MAX_ROWS
        rows = rows[:MAX_ROWS]
        return {
            "sql": sql,
            "columns": columns,
            "rows": [list(row) for row in rows],
            "row_count": len(rows),
            "truncated": truncated,
        }
    except sqlite3.OperationalError as exc:
        message = str(exc)
        if "interrupted" in message:
            message = "查询超时，请简化 SQL 或加 LIMIT"
        elif "not authorized" in message:
            message = "只允许 SELECT 查询，禁止写操作"
        return {"error": message, "sql": sql}
    except sqlite3.DatabaseError as exc:
        message = str(exc)
        if "not authorized" in message:
            message = "只允许 SELECT 查询，禁止写操作"
        return {"error": f"SQL 执行失败：{message}", "sql": sql}
    finally:
        if conn is not None:
            conn.close()


def _table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [row[0] for row in rows]


def _columns(conn: sqlite3.Connection, table: str) -> list[dict]:
    rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    return [
        {
            "name": row["name"],
            "type": row["type"],
            "notnull": bool(row["notnull"]),
            "primary_key": bool(row["pk"]),
        }
        for row in rows
    ]


def list_tables() -> list[dict]:
    conn = connect()
    try:
        result = []
        for table in _table_names(conn):
            count = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            result.append(
                {
                    "table": table,
                    "rows": count,
                    "description": TABLE_DESCRIPTIONS.get(table, ""),
                }
            )
        return result
    finally:
        conn.close()


def describe_table(table: str) -> dict:
    conn = connect()
    try:
        if table not in _table_names(conn):
            return {"error": f"表 {table} 不存在"}
        columns = _columns(conn, table)
        sample = []
        for col in columns:
            value = conn.execute(
                f'SELECT "{col["name"]}" FROM "{table}" '
                f'WHERE "{col["name"]}" IS NOT NULL LIMIT 1'
            ).fetchone()
            sample.append(
                {"column": col["name"], "example": value[0] if value else None}
            )
        return {
            "table": table,
            "description": TABLE_DESCRIPTIONS.get(table, ""),
            "columns": columns,
            "sample_values": sample,
        }
    finally:
        conn.close()


def sample_rows(table: str, limit: int = 5) -> dict:
    limit = max(1, min(int(limit), 20))
    conn = connect()
    try:
        if table not in _table_names(conn):
            return {"error": f"表 {table} 不存在"}
        rows = conn.execute(f'SELECT * FROM "{table}" LIMIT {limit}').fetchall()
        return {
            "table": table,
            "columns": [
                d[0]
                for d in conn.execute(f'SELECT * FROM "{table}" LIMIT 0').description
            ],
            "rows": [list(row) for row in rows],
        }
    finally:
        conn.close()


# 业务词 -> 表/字段同义词，弥补关键词匹配的召回不足
SCHEMA_SYNONYMS = {
    "销售额": ["order_items", "quantity", "unit_price", "amount"],
    "销量": ["order_items", "quantity"],
    "客单价": ["order_items", "unit_price", "orders"],
    "订单": ["orders", "order_items"],
    "用户": ["users"],
    "客户": ["users"],
    "地区": ["regions", "region_id"],
    "品类": ["categories", "category_id"],
    "商品": ["products"],
    "价格": ["price", "unit_price"],
}


def search_schema(query: str) -> list[dict]:
    """按关键词匹配表名、字段名和业务说明（MVP 版本，后续可换成向量检索）。"""
    tokens = [t.lower() for t in re.split(r"[\s,，、;；]+", query or "") if t]
    if not tokens:
        return []

    # 把业务词扩展成同义词，提升召回
    expanded = list(tokens)
    for token in tokens:
        expanded.extend(word.lower() for word in SCHEMA_SYNONYMS.get(token, []))
    # 去重，保持顺序
    expanded = list(dict.fromkeys(expanded))

    conn = connect()
    try:
        results = []
        for table in _table_names(conn):
            description = TABLE_DESCRIPTIONS.get(table, "")
            table_text = f"{table} {description}".lower()
            table_matched = any(token in table_text for token in expanded)

            matched_columns = []
            for col in _columns(conn, table):
                column_text = f"{table} {col['name']}".lower()
                if any(token in column_text for token in expanded):
                    matched_columns.append(col["name"])

            if table_matched or matched_columns:
                results.append(
                    {
                        "table": table,
                        "description": description,
                        "matched_columns": matched_columns,
                    }
                )
        return results
    finally:
        conn.close()


def get_schema_summary() -> str:
    """生成给 LLM 看的表结构摘要。"""
    conn = connect()
    try:
        lines = ["当前数据库结构（SQLite）："]
        for table in _table_names(conn):
            columns = _columns(conn, table)
            col_text = ", ".join(
                f"{c['name']}({c['type']})" if c["type"] else c["name"] for c in columns
            )
            lines.append(f"- {table}: {col_text}")
            if table in TABLE_DESCRIPTIONS:
                lines.append(f"  说明：{TABLE_DESCRIPTIONS[table]}")
        return "\n".join(lines)
    finally:
        conn.close()


# table_descriptions 可从 src/db.py 现有字典读取，或用 list_tables() + describe_table() 动态组装
def run_search_schema(query: str, top_k: int = 4) -> dict:
    return get_schema_retriever(dict(TABLE_DESCRIPTIONS)).search(query, top_k=top_k)

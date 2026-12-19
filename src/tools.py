"""Agent 可调用的工具：定义 schema + 执行分发。

设计原则：
- 参数用 Pydantic 风格的 JSON Schema 描述清楚，模型才知道怎么填；
- 工具失败时返回 {"error": ...} 而不是抛异常，模型可以据此自我纠正；
- 所有工具都只读，写操作在 db.execute_sql 的 authorizer 层被拦死。
"""

import json

from src import db
from src.knowledge import get_knowledge_base

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "list_tables",
            "description": "列出数据库里所有表、每张表的行数和业务说明。不知道有哪些表时先调它。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe_table",
            "description": "查看某张表的字段、类型、主键和示例值。写 SQL 前不确定字段名时调用。",
            "parameters": {
                "type": "object",
                "properties": {"table": {"type": "string", "description": "表名"}},
                "required": ["table"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sample_rows",
            "description": "查看某张表的前几行样例数据，用来理解字段的实际取值。",
            "parameters": {
                "type": "object",
                "properties": {
                    "table": {"type": "string", "description": "表名"},
                    "limit": {"type": "integer", "description": "行数，1-20，默认 5"},
                },
                "required": ["table"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_schema",
            "description": "用自然语言关键词搜索相关的表和字段，例如“销售额 品类”“用户 地区”。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词，空格分隔"}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": (
                "执行一条只读 SELECT 查询并返回结果。数据库是 SQLite；"
                "只能用 SELECT 或 WITH，禁止 INSERT/UPDATE/DELETE/DDL；"
                "结果最多返回 100 行，统计类问题请用聚合函数。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {"type": "string", "description": "要执行的 SQLite 查询语句"}
                },
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_chart",
            "description": (
                "执行一条查询并把结果包装成图表配置。需要给用户展示趋势/对比时调用。"
                "chart_type 支持 bar / line / pie。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {"type": "string", "description": "SQLite 查询语句"},
                    "chart_type": {
                        "type": "string",
                        "enum": ["bar", "line", "pie"],
                        "description": "图表类型",
                    },
                    "title": {"type": "string", "description": "图表标题"},
                    "x_field": {"type": "string", "description": "X 轴字段名（列名）"},
                    "y_field": {"type": "string", "description": "Y 轴字段名（列名）"},
                },
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_knowledge",
            "description": (
                "检索业务口径、表结构说明和 SQL 示例。"
                "遇到不确定的业务术语（客单价、环比、退款率、GMV、毛利率、复购率）"
                "或不确定表关系时，先调用它。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索关键词"}
                },
                "required": ["query"],
            },
        },
    },
]


def _generate_chart(args: dict) -> dict:
    chart_type = args.get("chart_type", "bar")
    if chart_type not in {"bar", "line", "pie"}:
        return {"error": "chart_type 仅支持 bar / line / pie"}
    result = db.execute_sql(args.get("sql", ""))
    if "error" in result:
        return result
    return {
        "chart": {
            "type": chart_type,
            "title": args.get("title", ""),
            "x": args.get("x_field"),
            "y": args.get("y_field"),
        },
        "columns": result["columns"],
        "data": result["rows"][:50],
    }


def execute_tool(name: str, arguments: dict) -> dict:
    """按工具名分发执行。任何异常都转成 error 字典，避免打断 agent 循环。"""
    if not isinstance(arguments, dict):
        return {"error": "工具参数必须是 JSON 对象"}
    try:
        if name == "list_tables":
            return {"tables": db.list_tables()}
        if name == "describe_table":
            return db.describe_table(arguments.get("table", ""))
        if name == "sample_rows":
            return db.sample_rows(arguments.get("table", ""), arguments.get("limit", 5))
        if name == "search_schema":
            return db.run_search_schema(arguments.get("query", ""))
        if name == "run_sql":
            return db.execute_sql(arguments.get("sql", ""))
        if name == "generate_chart":
            return _generate_chart(arguments)
        if name == "search_knowledge":
            results = get_knowledge_base().search(arguments.get("query", ""))
            return {"query": arguments.get("query", ""), "results": results}
        return {"error": f"未知工具：{name}"}
    except Exception as exc:  # noqa: BLE001 - 工具层兜底，保证 agent 不崩
        return {"error": f"工具执行失败：{exc}"}


def parse_tool_arguments(raw: str) -> tuple[dict, str | None]:
    """解析工具参数并返回结构化错误，供 Agent 回传给模型自行修正。"""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {}, None
    if isinstance(raw, dict):
        return raw, None
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        detail = getattr(exc, "msg", str(exc))
        return {}, f"工具参数不是合法 JSON：{detail}"
    if not isinstance(parsed, dict):
        return {}, "工具参数必须是 JSON 对象"
    return parsed, None


def parse_arguments(raw: str) -> dict:
    """兼容入口：仅返回解析后的参数字典。"""
    return parse_tool_arguments(raw)[0]

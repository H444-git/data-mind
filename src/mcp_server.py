"""DataMind MCP Server：用标准协议暴露只读数据库与知识检索工具。"""

import argparse

from mcp.server import MCPServer

from src import db
from src.knowledge import get_knowledge_base

mcp = MCPServer("DataMind SQL")


@mcp.tool()
def list_tables() -> list[dict]:
    """列出数据库中的表、行数和业务说明。"""
    return db.list_tables()


@mcp.tool()
def describe_table(table: str) -> dict:
    """查看指定表的字段类型、主键、业务说明和示例值。"""
    return db.describe_table(table)


@mcp.tool()
def sample_rows(table: str, limit: int = 5) -> dict:
    """查看指定表的前几行样例数据；limit 会被限制在 1 到 20。"""
    return db.sample_rows(table, limit)


@mcp.tool()
def search_schema(query: str, top_k: int = 4) -> dict:
    """用自然语言检索相关表和字段，支持向量与关键词混合召回。"""
    top_k = max(1, min(int(top_k), 10))
    return db.run_search_schema(query, top_k=top_k)


@mcp.tool()
def run_sql(sql: str) -> dict:
    """执行一条只读 SQLite SELECT/WITH 查询，最多返回 100 行。"""
    return db.execute_sql(sql)


@mcp.tool()
def search_knowledge(query: str, top_k: int = 4) -> dict:
    """检索业务口径、表结构说明和 SQL 示例。"""
    top_k = max(1, min(int(top_k), 10))
    return {
        "query": query,
        "results": get_knowledge_base().search(query, top_k=top_k),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="DataMind MCP Server")
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="传输方式：本地 MCP Host 用 stdio；远程部署用 streamable-http",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()

    if args.transport == "streamable-http":
        mcp.run(
            transport="streamable-http",
            host=args.host,
            port=args.port,
        )
    else:
        mcp.run()


if __name__ == "__main__":
    main()

"""DataMind MCP Server 的进程内协议测试。"""

import json

import anyio
from mcp import Client

from src.mcp_server import mcp


def _tool_payload(result) -> dict:
    return json.loads(result.content[0].text)


async def _exercise_server() -> None:
    async with Client(mcp, raise_exceptions=True) as client:
        tools = await client.list_tools()
        names = {tool.name for tool in tools.tools}
        assert {
            "list_tables",
            "describe_table",
            "sample_rows",
            "search_schema",
            "run_sql",
            "search_knowledge",
        } <= names

        query_result = await client.call_tool(
            "run_sql",
            {"sql": "SELECT COUNT(*) AS cnt FROM users"},
        )
        assert query_result.is_error is False
        payload = _tool_payload(query_result)
        assert payload["rows"] == [[300]]
        assert payload["row_count"] == 1

        delete_result = await client.call_tool(
            "run_sql",
            {"sql": "DELETE FROM users"},
        )
        delete_payload = _tool_payload(delete_result)
        assert "error" in delete_payload

        missing_result = await client.call_tool(
            "describe_table",
            {"table": "not_a_table"},
        )
        assert "error" in _tool_payload(missing_result)

        verify_result = await client.call_tool(
            "run_sql",
            {"sql": "SELECT COUNT(*) AS cnt FROM users"},
        )
        assert _tool_payload(verify_result)["rows"] == [[300]]


def test_mcp_lists_tools_and_keeps_readonly_safety():
    anyio.run(_exercise_server)

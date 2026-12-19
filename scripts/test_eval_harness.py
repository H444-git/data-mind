"""评测判定逻辑的单元测试。"""

from eval.run_eval import fault_status, terminal_query


def _tool(name, result):
    return {
        "type": "tool",
        "name": name,
        "arguments": {"sql": "SELECT 1"},
        "result": result,
    }


def test_terminal_query_never_falls_back_to_earlier_success():
    trace = [
        _tool("run_sql", {"rows": [[300]], "row_count": 1}),
        _tool("search_knowledge", {"results": []}),
    ]

    item, reason = terminal_query(trace)

    assert item is None
    assert reason == "terminal_tool_not_query"


def test_terminal_query_rejects_final_query_error():
    trace = [_tool("run_sql", {"error": "no such column"})]

    item, reason = terminal_query(trace)

    assert item is trace[0]
    assert reason == "terminal_query_error"


def test_terminal_query_accepts_chart_result():
    trace = [
        _tool(
            "generate_chart",
            {"columns": ["month", "sales"], "data": [["2026-01", 100.0]]},
        )
    ]

    item, reason = terminal_query(trace)

    assert item is trace[0]
    assert reason is None


def test_fault_status_requires_a_later_successful_retry():
    fault = {"tool": "run_sql"}
    only_error = [
        _tool("run_sql", {"error": "database is locked", "fault_injected": True})
    ]
    recovered = only_error + [_tool("run_sql", {"rows": [[1]], "row_count": 1})]

    assert fault_status(only_error, fault) == "not_recovered"
    assert fault_status(recovered, fault) == "recovered"
    assert fault_status([_tool("list_tables", {"tables": []})], fault) == "not_triggered"

"""DataMindAgent 核心循环的离线 mock 测试。"""

from types import SimpleNamespace

import pytest

from src.agent import DataMindAgent


class FakeMessage:
    def __init__(self, content=None, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls

    def model_dump(self, exclude_none=True):
        payload = {"role": "assistant"}
        if self.content is not None or not exclude_none:
            payload["content"] = self.content
        if self.tool_calls:
            payload["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.function.name,
                        "arguments": call.function.arguments,
                    },
                }
                for call in self.tool_calls
            ]
        return payload


def make_response(content=None, tool_calls=None, total_tokens=10):
    message = FakeMessage(content=content, tool_calls=tool_calls)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message)],
        usage=SimpleNamespace(total_tokens=total_tokens),
    )


def make_tool_call(call_id: str, name: str, arguments: str):
    return SimpleNamespace(
        id=call_id,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


class ScriptedCompletion:
    def __init__(self, responses):
        self._responses = iter(responses)
        self.requests = []

    def __call__(self, **kwargs):
        self.requests.append(kwargs)
        response = next(self._responses)
        if isinstance(response, Exception):
            raise response
        return response


def test_multiple_tool_calls_are_executed_and_fed_back_in_order():
    calls = []

    def execute(name, arguments):
        calls.append((name, arguments))
        return {"tool": name, "arguments": arguments}

    completion = ScriptedCompletion(
        [
            make_response(
                tool_calls=[
                    make_tool_call("call-1", "list_tables", "{}"),
                    make_tool_call(
                        "call-2", "search_knowledge", '{"query": "客单价"}'
                    ),
                ]
            ),
            make_response(content="结论已生成", total_tokens=7),
        ]
    )
    events = []
    agent = DataMindAgent(
        completion_fn=completion,
        tool_executor=execute,
    )

    answer = agent.chat(
        "客单价最高的品类是什么？",
        on_event=lambda kind, name, payload: events.append((kind, name, payload)),
    )

    assert answer == "结论已生成"
    assert calls == [
        ("list_tables", {}),
        ("search_knowledge", {"query": "客单价"}),
    ]

    tool_messages = [m for m in agent.messages if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_messages] == ["call-1", "call-2"]
    assert [item["name"] for item in agent.trace if item["type"] == "tool"] == [
        "list_tables",
        "search_knowledge",
    ]
    assert [event[0] for event in events] == [
        "tool_start",
        "tool_end",
        "tool_start",
        "tool_end",
    ]
    assert events[-1][2]["result"]["tool"] == "search_knowledge"


def test_tool_error_is_returned_to_model_and_retried():
    attempts = []

    def execute(name, arguments):
        attempts.append(arguments["sql"])
        if "missing_column" in arguments["sql"]:
            return {"error": "no such column: missing_column"}
        return {"columns": ["cnt"], "rows": [[300]], "row_count": 1}

    completion = ScriptedCompletion(
        [
            make_response(
                tool_calls=[
                    make_tool_call(
                        "bad-sql",
                        "run_sql",
                        '{"sql": "SELECT missing_column FROM users"}',
                    )
                ]
            ),
            make_response(
                tool_calls=[
                    make_tool_call(
                        "fixed-sql",
                        "run_sql",
                        '{"sql": "SELECT COUNT(*) AS cnt FROM users"}',
                    )
                ]
            ),
            make_response(content="共有 300 名用户"),
        ]
    )
    agent = DataMindAgent(completion_fn=completion, tool_executor=execute)

    answer = agent.chat("一共有多少名用户？")

    assert answer == "共有 300 名用户"
    assert len(attempts) == 2
    tool_trace = [item for item in agent.trace if item["type"] == "tool"]
    assert "error" in tool_trace[0]["result"]
    assert tool_trace[1]["result"]["rows"] == [[300]]
    error_message = next(
        m for m in agent.messages if m.get("tool_call_id") == "bad-sql"
    )
    assert "no such column" in error_message["content"]


@pytest.mark.parametrize(
    ("bad_arguments", "expected_error"),
    [
        ("{not-json", "不是合法 JSON"),
        ("[]", "必须是 JSON 对象"),
        ("42", "必须是 JSON 对象"),
    ],
)
def test_invalid_tool_arguments_are_fed_back_without_executing_tool(
    bad_arguments, expected_error
):
    executed = []

    def execute(name, arguments):
        executed.append(arguments)
        return {"columns": ["cnt"], "rows": [[48]], "row_count": 1}

    completion = ScriptedCompletion(
        [
            make_response(
                tool_calls=[
                    make_tool_call("invalid-arg", "run_sql", bad_arguments)
                ]
            ),
            make_response(
                tool_calls=[
                    make_tool_call(
                        "valid-arg", "run_sql", '{"sql": "SELECT COUNT(*) FROM products"}'
                    )
                ]
            ),
            make_response(content="共有 48 种商品"),
        ]
    )
    agent = DataMindAgent(completion_fn=completion, tool_executor=execute)

    answer = agent.chat("一共有多少种商品？")

    assert answer == "共有 48 种商品"
    assert executed == [{"sql": "SELECT COUNT(*) FROM products"}]
    invalid_result = next(
        item
        for item in agent.trace
        if item["type"] == "tool" and item["name"] == "run_sql"
    )
    assert "error" in invalid_result["result"]
    assert expected_error in invalid_result["result"]["error"]
    feedback = next(
        m for m in agent.messages if m.get("tool_call_id") == "invalid-arg"
    )
    assert expected_error in feedback["content"]


def test_max_steps_stops_runaway_tool_loop():
    completion = ScriptedCompletion(
        [
            make_response(
                tool_calls=[
                    make_tool_call(
                        f"loop-{i}", "run_sql", '{"sql": "SELECT 1"}'
                    )
                ]
            )
            for i in range(2)
        ]
    )
    executed = []
    agent = DataMindAgent(
        completion_fn=completion,
        tool_executor=lambda name, args: executed.append((name, args)) or {"rows": [[1]]},
        max_steps=2,
    )

    answer = agent.chat("不断调用工具")

    assert "上限" in answer
    assert len(executed) == 2
    assert len([item for item in agent.trace if item["type"] == "llm"]) == 2
    assert len([item for item in agent.trace if item["type"] == "tool"]) == 2


def test_exception_during_tool_execution_rolls_back_entire_turn():
    def execute(name, arguments):
        if arguments["sql"] == "boom":
            raise RuntimeError("tool exploded")
        return {"columns": ["cnt"], "rows": [[1]], "row_count": 1}

    completion = ScriptedCompletion(
        [
            make_response(
                tool_calls=[
                    make_tool_call("first-tool", "run_sql", '{"sql": "SELECT 1"}')
                ],
                total_tokens=11,
            ),
            make_response(content="第一轮完成", total_tokens=13),
            make_response(
                tool_calls=[
                    make_tool_call("boom-tool", "run_sql", '{"sql": "boom"}')
                ],
                total_tokens=17,
            ),
            make_response(content="回滚后仍可继续", total_tokens=5),
        ]
    )
    agent = DataMindAgent(completion_fn=completion, tool_executor=execute)
    agent.chat("第一轮")
    previous_messages = [dict(m) for m in agent.messages]
    previous_trace = [dict(item) for item in agent.trace]
    previous_tokens = agent.total_tokens

    with pytest.raises(RuntimeError, match="tool exploded"):
        agent.chat("触发异常")

    assert agent.messages == previous_messages
    assert agent.trace == previous_trace
    assert agent.total_tokens == previous_tokens

    answer = agent.chat("继续")
    assert answer == "回滚后仍可继续"
    assert agent.total_tokens == previous_tokens + 5


def test_reset_clears_state_but_keeps_dependencies():
    completion = ScriptedCompletion(
        [
            make_response(content="第一次回答", total_tokens=4),
            make_response(content="第二次回答", total_tokens=6),
        ]
    )
    agent = DataMindAgent(completion_fn=completion)
    agent.chat("第一问")

    agent.reset()

    assert len(agent.messages) == 1
    assert agent.messages[0]["role"] == "system"
    assert agent.trace == []
    assert agent.total_tokens == 0
    assert agent.chat("第二问") == "第二次回答"
    assert agent.total_tokens == 6

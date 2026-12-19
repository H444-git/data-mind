"""DataMind Agent 核心循环：LLM 决策 -> 调用工具 -> 观察结果 -> 继续决策。"""

import json
import time
from typing import Callable

from openai import APIConnectionError, APITimeoutError, OpenAI, RateLimitError

from src.config import API_KEY, BASE_URL, MAX_STEPS, MODEL
from src.prompts import build_system_prompt
from src.tools import TOOL_SCHEMAS, execute_tool, parse_tool_arguments

_client: OpenAI | None = None


def get_client() -> OpenAI:
    """懒加载 OpenAI 兼容客户端，避免没配 key 时一 import 就报错。"""
    global _client
    if _client is None:
        if not API_KEY:
            raise RuntimeError("缺少 LLM_API_KEY，请先在 .env 中配置")
        _client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
    return _client


def create_chat_completion(**kwargs):
    """调用模型；免费 Flash 模型偶发 429 时做退避重试。"""
    for attempt in range(4):
        try:
            return get_client().chat.completions.create(**kwargs)
        except (RateLimitError, APITimeoutError, APIConnectionError):
            if attempt == 3:
                raise
            time.sleep(3 * (attempt + 1))


class DataMindAgent:
    """一次会话对应一个 Agent 实例，messages 就是短期记忆。"""

    def __init__(
        self,
        *,
        completion_fn: Callable[..., object] | None = None,
        tool_executor: Callable[[str, dict], dict] | None = None,
        max_steps: int | None = None,
    ) -> None:
        self._completion_fn = completion_fn
        self._tool_executor = tool_executor
        self.max_steps = max(1, int(max_steps if max_steps is not None else MAX_STEPS))
        self._init_state()

    def _init_state(self) -> None:
        self.messages: list[dict] = [
            {"role": "system", "content": build_system_prompt()}
        ]
        self.trace: list[dict] = []
        self.total_tokens: int = 0

    def reset(self) -> None:
        self._init_state()

    def _complete(self, **kwargs):
        fn = self._completion_fn or create_chat_completion
        return fn(**kwargs)

    def _execute(self, name: str, arguments: dict) -> dict:
        fn = self._tool_executor or execute_tool
        return fn(name, arguments)

    def chat(self, user_input: str, on_event=None) -> str:
        """执行一轮完整对话，返回最终文本回答。

        on_event(kind, name, payload) 用于 UI 实时展示工具调用：
        kind 为 "tool_start" 或 "tool_end"。
        """
        msg_len = len(self.messages)
        trace_len = len(self.trace)
        prev_tokens = self.total_tokens
        self.messages.append({"role": "user", "content": user_input})

        try:
            for step in range(1, self.max_steps + 1):
                started = time.time()
                response = self._complete(
                    model=MODEL,
                    messages=self.messages,
                    tools=TOOL_SCHEMAS,
                    tool_choice="auto",
                    temperature=0.1,
                )
                llm_elapsed = round(time.time() - started, 3)

                usage = response.usage
                tokens = usage.total_tokens if usage else 0
                self.total_tokens += tokens

                message = response.choices[0].message
                # 历史中必须保留 tool_calls 与 id，下一轮 tool 消息才能正确配对。
                self.messages.append(message.model_dump(exclude_none=True))
                self.trace.append(
                    {
                        "step": step,
                        "type": "llm",
                        "elapsed": llm_elapsed,
                        "tokens": tokens,
                        "content": message.content,
                        "tool_calls": [
                            call.function.name for call in (message.tool_calls or [])
                        ],
                    }
                )

                if not message.tool_calls:
                    return message.content or "（模型没有返回内容）"

                for call in message.tool_calls:
                    arguments, argument_error = parse_tool_arguments(
                        call.function.arguments
                    )
                    if on_event:
                        on_event("tool_start", call.function.name, arguments)

                    started = time.time()
                    if argument_error:
                        result = {"error": argument_error}
                    else:
                        result = self._execute(call.function.name, arguments)
                    tool_elapsed = round(time.time() - started, 3)

                    self.trace.append(
                        {
                            "step": step,
                            "type": "tool",
                            "name": call.function.name,
                            "arguments": arguments,
                            "result": result,
                            "elapsed": tool_elapsed,
                        }
                    )
                    if on_event:
                        on_event(
                            "tool_end",
                            call.function.name,
                            {"result": result, "elapsed": tool_elapsed},
                        )

                    self.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": json.dumps(result, ensure_ascii=False),
                        }
                    )

            return "这个问题的步骤超过上限，我已停止继续调用工具。请缩小问题范围后重试。"
        except Exception:
            # 事务式回滚：不把半截 assistant/tool 消息、trace 或 token 留给后续轮次。
            del self.messages[msg_len:]
            del self.trace[trace_len:]
            self.total_tokens = prev_tokens
            raise

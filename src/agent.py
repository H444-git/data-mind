"""Agent 核心循环：LLM 决策 -> 调用工具 -> 观察结果 -> 继续决策。

这就是面试要讲清楚的 ReAct 循环，手写而不是套框架：
每一轮把模型返回的 tool_calls 真正执行，再把结果作为 role=tool 的消息喂回去，
直到模型不再调用工具，输出最终回答。
"""

import json
import time

from openai import APIConnectionError, APITimeoutError, OpenAI, RateLimitError

from src.config import API_KEY, BASE_URL, MAX_STEPS, MODEL
from src.prompts import build_system_prompt
from src.tools import TOOL_SCHEMAS, execute_tool, parse_arguments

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


class Agent:
    """一次会话对应一个 Agent 实例，messages 就是短期记忆。"""

    def __init__(self) -> None:
        self.messages: list[dict] = [
            {"role": "system", "content": build_system_prompt()}
        ]
        self.trace: list[dict] = []
        self.total_tokens: int = 0

    def reset(self) -> None:
        self.__init__()

    def chat(self, user_input: str, on_event=None) -> str:
        """执行一轮完整对话，返回最终文本回答。

        on_event(kind, name, payload) 用于 UI 实时展示工具调用：
        kind 为 "tool_start" 或 "tool_end"。
        """
        self.messages.append({"role": "user", "content": user_input})

        for step in range(1, MAX_STEPS + 1):
            started = time.time()
            response = create_chat_completion(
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
            # 把 assistant 消息原样写回历史，tool_calls 的 id 后面要用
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

            # 没有工具调用 = 模型已经想清楚了，直接返回最终回答
            if not message.tool_calls:
                return message.content or "（模型没有返回内容）"

            for call in message.tool_calls:
                arguments = parse_arguments(call.function.arguments)
                if on_event:
                    on_event("tool_start", call.function.name, arguments)

                started = time.time()
                result = execute_tool(call.function.name, arguments)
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
                    on_event("tool_end", call.function.name, result)

                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )

        return "这个问题需要的步骤太多，我先停下了。可以把问题拆小一点再问。"

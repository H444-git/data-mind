import json
import time

from openai import APIConnectionError, APITimeoutError, OpenAI, RateLimitError

from src.config import API_KEY, BASE_URL, MAX_STEPS, MODEL
from src.prompts import build_system_prompt
from src.tools import TOOL_SCHEMAS, execute_tool, parse_arguments

_client: OpenAI | None = None


def get_client() -> OpenAI:
    """确认是否有api key可用来调用大模型"""
    global _client
    if not _client:
        if not API_KEY:
            raise RuntimeError("请配置api key")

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


class AgentRewrite:
    def __init__(self) -> None:
        self.messages: list[dict] = [
            {"role": "system", "content": build_system_prompt()},
        ]
        self.trace: list[dict] = []
        self.total_tokens: int = 0

    def reset(self) -> None:
        self.__init__()

    def chat(self, question: str, on_event=None) -> str:
        msg_len = len(self.messages)
        trace_len = len(self.trace)
        prev_tokens = self.total_tokens
        message = {"role": "user", "content": question}
        self.messages.append(message)
        try:
            for step in range(1, MAX_STEPS + 1):
                start_time = time.time()
                response = create_chat_completion(
                    messages=self.messages,
                    model=MODEL,
                    tools=TOOL_SCHEMAS,
                    tool_choice="auto",
                    temperature=0.1,
                )
                end_time = time.time()
                elapsed = round(end_time - start_time, 3)
                message = response.choices[0].message.model_dump(exclude_none=True)
                self.messages.append(message)
                usage = response.usage.total_tokens if response.usage else 0
                self.total_tokens += usage
                content = response.choices[0].message.content
                tool_calls = response.choices[0].message.tool_calls
                self.trace.append(
                    {
                        "step": step,
                        "type": "llm",
                        "elapsed": elapsed,
                        "tokens": usage,
                        "content": content,
                        "tool_calls": [c.function.name for c in (tool_calls or [])],
                    }
                )

                if not tool_calls:
                    return response.choices[0].message.content or "大模型无法回答"

                for tool in tool_calls:
                    tool_id = tool.id
                    tool_name = tool.function.name
                    json_arguments = tool.function.arguments
                    arguments = parse_arguments(json_arguments)
                    if on_event:
                        on_event("tool_start", tool_name, arguments)
                    start_time = time.time()
                    tool_response = execute_tool(tool_name, arguments)
                    end_time = time.time()
                    elapsed = round(end_time - start_time, 3)
                    if on_event:
                        on_event(
                            "tool_end",
                            tool_name,
                            {"result": tool_response, "elapsed": elapsed},
                        )
                    self.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_id,
                            "content": json.dumps(tool_response, ensure_ascii=False),
                        }
                    )
                    self.trace.append(
                        {
                            "step": step,
                            "type": "tool",
                            "name": tool_name,
                            "arguments": arguments,
                            "result": tool_response,
                            "elapsed": elapsed,
                        }
                    )

            return "大模型回复失败，当前问题需要被拆分成更小的步骤"
        except Exception:
            del self.messages[msg_len:]
            del self.trace[trace_len:]
            self.total_tokens = prev_tokens
            raise

"""AgentRewrite 手动验收脚本。

运行（在项目根目录）：
    .venv/Scripts/python.exe scripts/check_agent_rewrite.py

每一项输出 OK / FAIL，出现 FAIL 的地方就是还要改的。
"""

import inspect
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agent_rewrite import AgentRewrite  # noqa: E402


def check_signature() -> bool:
    sig = inspect.signature(AgentRewrite.chat)
    has_on_event = "on_event" in sig.parameters
    print(f"[1] chat 签名：{sig}")
    print(f"    on_event 参数：{'OK' if has_on_event else 'FAIL（还没加）'}")
    return has_on_event


def check_basic():
    print("\n[2] 基础问答：一共有多少名用户？")
    agent = AgentRewrite()
    try:
        answer = agent.chat("一共有多少名用户？")
    except Exception as exc:  # noqa: BLE001
        print(f"    FAIL：{type(exc).__name__}: {exc}")
        return None
    print(f"    回答：{answer[:80]}")
    print(f"    trace 条数：{len(agent.trace)}")
    return agent


def check_trace_json(agent) -> None:
    print("\n[3] trace 能否 JSON 序列化")
    try:
        json.dumps(agent.trace, ensure_ascii=False)
        print("    OK")
    except TypeError as exc:
        print(f"    FAIL：{exc}")


def check_steps(agent) -> None:
    print("\n[4] trace 的 step 字段")
    pairs = [(item.get("type"), item.get("step")) for item in agent.trace]
    print(f"    {pairs}")
    missing = any(step is None for _, step in pairs)
    print(f"    是否全部有 step：{'FAIL' if missing else 'OK'}")


def check_tool_content(agent) -> None:
    print("\n[5] tool 消息里的中文是否被转义")
    tool_messages = [m for m in agent.messages if m.get("role") == "tool"]
    if not tool_messages:
        print("    没有 tool 消息，跳过")
        return
    content = tool_messages[-1]["content"]
    escaped = "\\u" in content
    print(f"    {'FAIL：出现了 \\\\u 转义' if escaped else 'OK：中文未转义'}")


def check_on_event() -> None:
    print("\n[6] on_event 回调：上个月各品类销售额排名")
    events = []

    def show(kind, name, payload):
        events.append((kind, name))
        print(f"    [{kind}] {name}")

    agent = AgentRewrite()
    try:
        agent.chat("上个月各品类销售额排名", on_event=show)
    except TypeError as exc:
        print(f"    FAIL：{exc}")
        return
    print(f"    捕获到 {len(events)} 个事件：{'OK' if events else 'FAIL（没有事件）'}")


def check_direct_answer() -> None:
    print("\n[7] 不需要工具时直接回答：你好")
    agent = AgentRewrite()
    try:
        answer = agent.chat("你好")
    except Exception as exc:  # noqa: BLE001
        print(f"    FAIL：{type(exc).__name__}: {exc}")
        return
    tool_steps = [item for item in agent.trace if item.get("type") == "tool"]
    print(f"    回答：{answer[:60]}")
    print(f"    工具调用次数：{len(tool_steps)}（应为 0）")


def main() -> None:
    print("=" * 50)
    print("AgentRewrite 验收")
    print("=" * 50)
    has_on_event = check_signature()
    agent = check_basic()
    if agent:
        check_trace_json(agent)
        check_steps(agent)
        check_tool_content(agent)
    if has_on_event:
        check_on_event()
    else:
        print("\n[6] on_event 回调：跳过（签名里没有 on_event）")
    check_direct_answer()
    print("\n" + "=" * 50)
    print("跑完对照：上面出现 FAIL 的地方就是还要改的。")
    print("=" * 50)


if __name__ == "__main__":
    main()

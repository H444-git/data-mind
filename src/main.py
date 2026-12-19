"""命令行入口：先在终端把 agent 跑通，再考虑 Web。

运行：
    python -m src.main
    python -m src.main --ask "上个月各品类的销售额排名"
"""

import argparse
import json
import sys

from src.agent import DataMindAgent
from src.config import API_KEY, MODEL


def print_event(kind: str, name: str, payload) -> None:
    if kind == "tool_start":
        args = json.dumps(payload, ensure_ascii=False)
        if len(args) > 160:
            args = args[:160] + "..."
        print(f"  ↳ 调用工具 {name} {args}")
    else:
        wrapped = payload if isinstance(payload, dict) else {}
        result = wrapped.get("result", wrapped)
        elapsed = wrapped.get("elapsed")
        suffix = f"（{elapsed}s）" if elapsed is not None else ""
        if isinstance(result, dict) and "error" in result:
            print(f"  ↳ 工具失败：{result['error']}{suffix}")
        elif isinstance(result, dict) and "row_count" in result:
            print(f"  ↳ 工具完成，返回 {result['row_count']} 行{suffix}")
        else:
            print(f"  ↳ 工具完成{suffix}")


def summarize_trace(trace: list[dict]) -> str:
    lines = []
    for item in trace:
        if item["type"] == "llm":
            calls = ", ".join(item["tool_calls"]) or "无"
            lines.append(
                f"步骤 {item['step']} LLM  {item['elapsed']}s  "
                f"{item['tokens']} tokens  调用：{calls}"
            )
        else:
            status = "失败" if "error" in item.get("result", {}) else "成功"
            lines.append(
                f"步骤 {item['step']} 工具 {item['name']}  {item['elapsed']}s  {status}"
            )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="DataMind CLI")
    parser.add_argument("--ask", type=str, help="问一个问题后退出，便于脚本测试")
    args = parser.parse_args()

    if not API_KEY:
        print("没有检测到 LLM_API_KEY。请复制 .env.example 为 .env 并填入 key。")
        sys.exit(1)

    agent = DataMindAgent()

    if args.ask:
        print(f"你：{args.ask}")
        answer = agent.chat(args.ask, on_event=print_event)
        print(f"\n助手：{answer}")
        print(f"\n本轮 token：{agent.total_tokens}")
        return

    print("=" * 56)
    print(f"DataMind  CLI  模型：{MODEL}")
    print("命令：/new 新会话  /trace 查看调用轨迹  /quit 退出")
    print("试试：上个月各品类的销售额排名，画个柱状图")
    print("=" * 56)

    while True:
        try:
            question = input("\n你：").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见")
            break

        if not question:
            continue
        if question in {"/quit", "quit", "exit", "q"}:
            print("再见")
            break
        if question == "/new":
            agent.reset()
            print("已开启新会话")
            continue
        if question == "/trace":
            print(summarize_trace(agent.trace[-12:]))
            continue

        answer = agent.chat(question, on_event=print_event)
        print(f"\n助手：{answer}")


if __name__ == "__main__":
    main()

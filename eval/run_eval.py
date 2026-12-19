"""DataMind 多轮评测脚本。

默认读取 48 道内部评测题并运行 3 次，统计任务成功率、逐题稳定率、
Token、延迟、分类结果与失败分布。
"""

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agent import DataMindAgent  # noqa: E402
from src.config import MODEL  # noqa: E402
from src.db import execute_sql  # noqa: E402
from src.security import redact_obj, redact_secrets  # noqa: E402
from src.tools import TOOL_SCHEMAS, execute_tool  # noqa: E402

DEFAULT_QUESTIONS = ROOT / "eval" / "benchmark_questions.json"
DEFAULT_OUT = ROOT / "eval" / "results.json"
DEFAULT_SUMMARY_OUT = ROOT / "eval" / "benchmark_summary.json"

CATEGORIES = (
    "text_to_sql",
    "rag_metric",
    "tool_selection",
    "error_recovery",
)
QUERY_TOOLS = {"run_sql", "generate_chart"}
TOOL_NAMES = {schema["function"]["name"] for schema in TOOL_SCHEMAS}


def normalize(value):
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, str):
        return value.strip()
    return value


def rows_of(tool_name: str, result: dict | None):
    if not result or "error" in result:
        return None
    raw_rows = result.get("rows") if tool_name == "run_sql" else result.get("data")
    if raw_rows is None:
        return None
    return [tuple(normalize(value) for value in row) for row in raw_rows]


def result_equal(agent_rows, reference_rows, ordered: bool) -> bool:
    if agent_rows is None or reference_rows is None:
        return False
    if len(agent_rows) != len(reference_rows):
        return False
    if ordered:
        return agent_rows == reference_rows
    return sorted(agent_rows, key=repr) == sorted(reference_rows, key=repr)


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * p
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def load_questions(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_dataset(
    questions: list[dict],
) -> tuple[list[str], dict[str, list[tuple] | None]]:
    errors: list[str] = []
    references: dict[str, list[tuple] | None] = {}
    seen_ids: set[str] = set()

    if not questions:
        errors.append("评测集为空")
        return errors, references

    for index, item in enumerate(questions, start=1):
        qid = str(item.get("id") or f"#{index}")
        if not item.get("id"):
            errors.append(f"{qid}: 缺少 id")
        elif qid in seen_ids:
            errors.append(f"{qid}: id 重复")
        seen_ids.add(qid)

        if item.get("category") not in CATEGORIES:
            errors.append(f"{qid}: 未知 category={item.get('category')!r}")
        if not str(item.get("question", "")).strip():
            errors.append(f"{qid}: 缺少 question")

        required = item.get("required_tools", [])
        forbidden = item.get("forbidden_tools", [])
        for field, values in (
            ("required_tools", required),
            ("forbidden_tools", forbidden),
        ):
            if not isinstance(values, list):
                errors.append(f"{qid}: {field} 必须是数组")
                continue
            unknown = sorted(set(values) - TOOL_NAMES)
            if unknown:
                errors.append(f"{qid}: {field} 含未知工具 {unknown}")
        if isinstance(required, list) and isinstance(forbidden, list):
            overlap = sorted(set(required) & set(forbidden))
            if overlap:
                errors.append(f"{qid}: required/forbidden 冲突 {overlap}")

        final_tool = item.get("final_tool")
        if final_tool is not None and final_tool not in QUERY_TOOLS:
            errors.append(f"{qid}: final_tool 必须是 run_sql 或 generate_chart")

        fault = item.get("fault_injection")
        if fault is not None:
            if fault.get("tool") not in TOOL_NAMES:
                errors.append(f"{qid}: fault_injection.tool 未知")
            if fault.get("mode") != "error_once":
                errors.append(f"{qid}: fault_injection.mode 仅支持 error_once")
            if not str(fault.get("message", "")).strip():
                errors.append(f"{qid}: fault_injection.message 不能为空")

        reference_sql = item.get("reference_sql")
        if reference_sql:
            result = execute_sql(reference_sql)
            if "error" in result:
                errors.append(f"{qid}: 参考 SQL 执行失败：{result['error']}")
                references[qid] = None
            else:
                rows = rows_of("run_sql", result)
                references[qid] = rows
                if not rows:
                    errors.append(f"{qid}: 参考 SQL 返回空结果")
        elif final_tool is not None:
            errors.append(f"{qid}: 设置 final_tool 时必须提供 reference_sql")

    return errors, references


class FaultInjector:
    """在目标工具第一次调用时注入一次结构化错误，用于验证报错恢复。"""

    def __init__(self, fault: dict | None):
        self.fault = fault
        self.triggered = False

    def __call__(self, name: str, arguments: dict) -> dict:
        if (
            self.fault
            and not self.triggered
            and name == self.fault.get("tool")
        ):
            self.triggered = True
            return {
                "error": self.fault.get(
                    "message", "模拟工具暂时不可用，请重试。"
                ),
                "fault_injected": True,
            }
        return execute_tool(name, arguments)


def fault_status(trace: list[dict], fault: dict | None) -> str:
    if not fault:
        return "not_applicable"
    tool_items = [
        item
        for item in trace
        if item.get("type") == "tool" and item.get("name") == fault.get("tool")
    ]
    fault_index = next(
        (
            index
            for index, item in enumerate(tool_items)
            if item.get("result", {}).get("fault_injected")
        ),
        None,
    )
    if fault_index is None:
        return "not_triggered"
    recovered = any(
        "error" not in item.get("result", {})
        for item in tool_items[fault_index + 1 :]
    )
    return "recovered" if recovered else "not_recovered"


def terminal_query(trace: list[dict]):
    """只接受本轮最后一次工具调用；绝不回退搜索中间探索 SQL。"""
    tool_items = [item for item in trace if item.get("type") == "tool"]
    if not tool_items:
        return None, "no_tool_calls"
    last = tool_items[-1]
    if last.get("name") not in QUERY_TOOLS:
        return None, "terminal_tool_not_query"
    if "error" in last.get("result", {}):
        return last, "terminal_query_error"
    return last, None


def evaluate_attempt(
    item: dict,
    run_number: int,
    reference_rows,
) -> dict:
    injector = FaultInjector(item.get("fault_injection"))
    agent = DataMindAgent(tool_executor=injector)
    started = time.time()
    error_detail = None
    try:
        answer = agent.chat(item["question"])
    except Exception as exc:  # noqa: BLE001 - 单题失败不应中断整轮评测
        answer = ""
        error_detail = redact_secrets(f"{type(exc).__name__}: {exc}")
    latency = round(time.time() - started, 3)

    trace = agent.trace
    tool_items = [entry for entry in trace if entry.get("type") == "tool"]
    tool_counts = Counter(entry.get("name") for entry in tool_items)
    failure_reasons: list[str] = []

    if error_detail:
        failure_reasons.append(f"unhandled_exception:{error_detail}")

    # 正常结束时应以一条无 tool_calls 的 llm trace 收尾；停在 tool 说明步数耗尽
    max_steps_exceeded = bool(trace) and trace[-1].get("type") == "tool"
    if max_steps_exceeded:
        failure_reasons.append("max_steps_exceeded")

    fault = item.get("fault_injection")
    recovered = fault_status(trace, fault)
    if fault and recovered == "not_triggered":
        failure_reasons.append("fault_not_triggered")
    elif fault and recovered == "not_recovered":
        failure_reasons.append("error_not_recovered")

    for tool_name in item.get("required_tools", []):
        if tool_counts.get(tool_name, 0) == 0:
            failure_reasons.append(f"missing_required_tool:{tool_name}")
    for tool_name in item.get("forbidden_tools", []):
        if tool_counts.get(tool_name, 0) > 0:
            failure_reasons.append(f"forbidden_tool_used:{tool_name}")

    terminal_item = None
    terminal_reason = None
    agent_rows = None
    if item.get("reference_sql"):
        terminal_item, terminal_reason = terminal_query(trace)
        expected_final_tool = item.get("final_tool", "run_sql")
        if terminal_reason == "terminal_query_error":
            failure_reasons.append("terminal_query_error")
        elif terminal_item is None:
            failure_reasons.append("no_terminal_query")
        elif terminal_item.get("name") != expected_final_tool:
            failure_reasons.append(
                f"wrong_terminal_tool:{terminal_item.get('name')}"
                f"!={expected_final_tool}"
            )
        else:
            agent_rows = rows_of(terminal_item["name"], terminal_item.get("result"))
            if not result_equal(
                agent_rows,
                reference_rows,
                item.get("ordered", False),
            ):
                failure_reasons.append("result_mismatch")

    if not str(answer or "").strip():
        failure_reasons.append("empty_answer")

    priority = (
        "unhandled_exception",
        "max_steps_exceeded",
        "fault_not_triggered",
        "error_not_recovered",
        "missing_required_tool",
        "forbidden_tool_used",
        "terminal_query_error",
        "no_terminal_query",
        "wrong_terminal_tool",
        "result_mismatch",
        "empty_answer",
    )
    failure_type = "passed"
    for candidate in priority:
        if any(reason.startswith(candidate) for reason in failure_reasons):
            failure_type = candidate
            break

    return {
        "id": item["id"],
        "run": run_number,
        "category": item["category"],
        "tags": item.get("tags", []),
        "question": item["question"],
        "success": not failure_reasons,
        "failure_type": failure_type,
        "failure_reasons": failure_reasons,
        "latency": latency,
        "tokens": agent.total_tokens,
        "steps": len([entry for entry in trace if entry.get("type") == "llm"]),
        "tools": [entry.get("name") for entry in tool_items],
        "fault_status": recovered,
        "terminal_tool": (
            terminal_item.get("name") if terminal_item is not None else None
        ),
        "terminal_sql": (
            (terminal_item.get("arguments") or {}).get("sql")
            if terminal_item is not None
            else None
        ),
        "agent_rows": agent_rows,
        "reference_rows": reference_rows,
        "answer": redact_secrets(answer),
        "trace": redact_obj(agent.trace),
    }


def _aggregate(results: list[dict], runs: int) -> dict:
    attempts = len(results)
    passed = sum(1 for result in results if result["success"])
    by_question: dict[str, list[bool]] = defaultdict(list)
    for result in results:
        by_question[result["id"]].append(result["success"])

    question_count = len(by_question)
    question_pass = sum(any(values) for values in by_question.values())
    consistent_pass = sum(
        len(values) == runs and all(values) for values in by_question.values()
    )
    latencies = [result["latency"] for result in results]
    total_tokens = sum(result["tokens"] for result in results)

    return {
        "questions": question_count,
        "runs": runs,
        "attempts": attempts,
        "passed": passed,
        "success_rate": round(passed / attempts * 100, 1) if attempts else 0.0,
        "question_pass_rate": (
            round(question_pass / question_count * 100, 1) if question_count else 0.0
        ),
        "consistent_pass_rate": (
            round(consistent_pass / question_count * 100, 1)
            if question_count
            else 0.0
        ),
        "total_tokens": total_tokens,
        "avg_tokens": round(total_tokens / attempts, 1) if attempts else 0.0,
        "avg_latency": round(statistics.fmean(latencies), 3) if latencies else 0.0,
        "p50_latency": round(percentile(latencies, 0.50), 3),
        "p95_latency": round(percentile(latencies, 0.95), 3),
    }


def build_summary(
    results: list[dict],
    runs: int,
    question_count: int,
) -> dict:
    by_category = {}
    for category in CATEGORIES:
        subset = [result for result in results if result["category"] == category]
        if subset:
            by_category[category] = _aggregate(subset, runs)

    failures = [result for result in results if not result["success"]]
    failure_counts = Counter(result["failure_type"] for result in failures)
    failure_tags = Counter(
        tag for result in failures for tag in result.get("tags", [])
    )
    examples: dict[str, list[str]] = {}
    for result in failures:
        ids = examples.setdefault(result["failure_type"], [])
        if result["id"] not in ids and len(ids) < 5:
            ids.append(result["id"])

    per_run = []
    for run_number in range(1, runs + 1):
        subset = [result for result in results if result["run"] == run_number]
        passed = sum(1 for result in subset if result["success"])
        per_run.append(
            {
                "run": run_number,
                "attempts": len(subset),
                "passed": passed,
                "success_rate": (
                    round(passed / len(subset) * 100, 1) if subset else 0.0
                ),
                "total_tokens": sum(result["tokens"] for result in subset),
                "avg_latency": (
                    round(
                        statistics.fmean(result["latency"] for result in subset),
                        3,
                    )
                    if subset
                    else 0.0
                ),
            }
        )

    return {
        "config": {
            "model": MODEL,
            "question_count": question_count,
            "runs": runs,
            "attempts": len(results),
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        },
        "overall": _aggregate(results, runs),
        "by_category": by_category,
        "per_run": per_run,
        "failure_counts": dict(failure_counts.most_common()),
        "failure_tags": dict(failure_tags.most_common()),
        "failure_examples": examples,
    }


def print_summary(summary: dict) -> None:
    overall = summary["overall"]
    print("\n" + "=" * 64)
    print(
        f"任务成功率：{overall['passed']}/{overall['attempts']} "
        f"({overall['success_rate']}%)"
    )
    print(
        f"逐题至少成功一次：{overall['question_pass_rate']}%  "
        f"多次全部成功：{overall['consistent_pass_rate']}%"
    )
    print(
        f"Token：总计 {overall['total_tokens']}，"
        f"均值 {overall['avg_tokens']}"
    )
    print(
        f"延迟：均值 {overall['avg_latency']}s，"
        f"P50 {overall['p50_latency']}s，P95 {overall['p95_latency']}s"
    )
    print("-" * 64)
    for category, stats in summary["by_category"].items():
        print(
            f"{category:<16} {stats['passed']}/{stats['attempts']} "
            f"({stats['success_rate']}%)  "
            f"avg {stats['avg_latency']}s / {stats['avg_tokens']} tok"
        )
    if summary["failure_counts"]:
        print("-" * 64)
        print("失败分类：")
        for name, count in summary["failure_counts"].items():
            print(f"  {name:<28} {count}")
    print("=" * 64)


def main() -> None:
    parser = argparse.ArgumentParser(description="DataMind 多轮评测")
    parser.add_argument("--questions", default=str(DEFAULT_QUESTIONS))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--summary-out", default=str(DEFAULT_SUMMARY_OUT))
    parser.add_argument("--runs", type=int, default=3, help="每道题运行次数")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 题")
    parser.add_argument("--id", default="", help="逗号分隔的题目 ID")
    parser.add_argument(
        "--category",
        choices=CATEGORIES,
        default="",
        help="只跑某一类任务",
    )
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument(
        "--save",
        action="store_true",
        help="子集运行也写入结果文件",
    )
    args = parser.parse_args()

    if args.runs < 1:
        raise SystemExit("--runs 必须 >= 1")
    if args.limit < 0:
        raise SystemExit("--limit 必须 >= 0")

    questions_path = Path(args.questions)
    if not questions_path.exists():
        raise SystemExit(f"找不到题目文件：{questions_path}")

    all_questions = load_questions(questions_path)
    errors, references = validate_dataset(all_questions)
    if errors:
        raise SystemExit("评测集校验失败：\n- " + "\n- ".join(errors))

    questions = list(all_questions)
    filtered = False
    if args.id:
        wanted = [value.strip() for value in args.id.split(",") if value.strip()]
        by_id = {item["id"]: item for item in questions}
        missing = [qid for qid in wanted if qid not in by_id]
        if missing:
            raise SystemExit(f"找不到题目：{', '.join(missing)}")
        questions = [by_id[qid] for qid in wanted]
        filtered = True
    if args.category:
        questions = [
            item for item in questions if item["category"] == args.category
        ]
        filtered = True
    if args.limit:
        questions = questions[: args.limit]
        filtered = True

    if not questions:
        raise SystemExit("筛选后没有可运行的题目")

    results = []
    for run_number in range(1, args.runs + 1):
        for item in questions:
            result = evaluate_attempt(
                item,
                run_number,
                references.get(item["id"]),
            )
            results.append(result)
            if args.verbose:
                mark = "PASS" if result["success"] else "FAIL"
                print(
                    f"\n[{item['id']} run {run_number}/{args.runs}] {mark} "
                    f"{result['latency']}s steps={result['steps']} "
                    f"tokens={result['tokens']}"
                )
                print(f"  问题：{item['question']}")
                print(f"  工具：{result['tools']}")
                print(f"  最终 SQL：{result['terminal_sql'] or '（无）'}")
                if not result["success"]:
                    print(f"  失败原因：{result['failure_reasons']}")
                    print(f"  Agent 行：{result['agent_rows']}")
                    print(f"  参考行：{result['reference_rows']}")
            else:
                mark = "PASS" if result["success"] else "FAIL"
                print(
                    f"{mark} {item['id']} run={run_number}/{args.runs} "
                    f"{result['latency']}s {result['tokens']}tok"
                )

    summary = build_summary(results, args.runs, len(questions))
    print_summary(summary)

    out_path = Path(args.out)
    summary_path = Path(args.summary_out)
    if filtered and not args.save:
        print(
            f"本次为子集运行，未覆盖 {out_path} 与 {summary_path}"
            "（加 --save 可保存）"
        )
        return

    out_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(
            {"summary": summary, "results": results},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"详细结果：{out_path}")
    print(f"汇总指标：{summary_path}")


if __name__ == "__main__":
    main()

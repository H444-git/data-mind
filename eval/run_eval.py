"""评测脚本：跑一遍问题集，计算执行准确率等指标。

运行（项目根目录）：
    python eval/run_eval.py
    python eval/run_eval.py --questions eval/blind_questions.json --out eval/blind_results_v1.json --verbose
    python eval/run_eval.py --id b01,b02,b11 --verbose

判定方式（Execution Accuracy）：
取 agent 最后一次成功 run_sql 的结果集，和 reference_sql 的结果集对比。
行数、列数、值都要一致（float 保留两位小数）；ordered=true 的题目按顺序比较。
"""

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agent_rewrite import AgentRewrite  # noqa: E402
from src.db import execute_sql  # noqa: E402

QUESTIONS_PATH = Path(__file__).resolve().parent / "blind_questions.json"
RESULTS_PATH = Path(__file__).resolve().parent / "results.json"


def normalize(value):
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, str):
        return value.strip()
    return value


def rows_of(result: dict):
    if not result or "error" in result:
        return None
    return [tuple(normalize(value) for value in row) for row in result["rows"]]


def result_equal(agent_rows, reference_rows, ordered: bool) -> bool:
    if agent_rows is None or reference_rows is None:
        return False
    if len(agent_rows) != len(reference_rows):
        return False
    if ordered:
        return agent_rows == reference_rows
    return sorted(agent_rows, key=repr) == sorted(reference_rows, key=repr)


def last_sql_result(trace: list[dict]):
    for item in reversed(trace):
        if (
            item["type"] == "tool"
            and item["name"] == "run_sql"
            and "error" not in item["result"]
        ):
            return item["result"]
    return None


def run_one(item: dict, verbose: bool = False) -> dict:
    agent = AgentRewrite()
    started = time.time()
    answer = agent.chat(item["question"])
    latency = round(time.time() - started, 2)

    sql_result = last_sql_result(agent.trace)
    agent_rows = rows_of(sql_result)

    reference = execute_sql(item["reference_sql"])
    reference_rows = rows_of(reference)
    passed = result_equal(agent_rows, reference_rows, item.get("ordered", False))

    llm_steps = [t for t in agent.trace if t["type"] == "llm"]
    sql_valid = any(
        t["type"] == "tool" and t["name"] == "run_sql" and "error" not in t["result"]
        for t in agent.trace
    )

    if verbose:
        mark = "PASS" if passed else "FAIL"
        print(f"\n[{item['id']}] {mark}  {latency}s  steps={len(llm_steps)}")
        print(f"  问：{item['question']}")
        print(f"  SQL：{(sql_result or {}).get('sql') or '（未记录）'}")
        if not passed:
            print(f"  agent 结果：{agent_rows}")
            print(f"  标准结果  ：{reference_rows}")
            print(f"  回答：{answer[:200]}")

    return {
        "id": item["id"],
        "question": item["question"],
        "passed": passed,
        "sql_valid": sql_valid,
        "latency": latency,
        "steps": len(llm_steps),
        "tokens": agent.total_tokens,
        "agent_rows": agent_rows,
        "reference_rows": reference_rows,
        "answer": answer,
        "trace": agent.trace,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 题")
    parser.add_argument(
        "--id",
        type=str,
        default="",
        help="只跑指定题目，多个用逗号分隔，例如 --id q27 或 --id q24,q33",
    )
    parser.add_argument("--verbose", action="store_true", help="打印每题详情")
    parser.add_argument(
        "--save",
        action="store_true",
        help="子集运行也写入 --out 指定的结果文件（默认只有全量运行才覆盖）",
    )
    parser.add_argument(
        "--questions",
        type=str,
        default=str(QUESTIONS_PATH),
        help="评测题目 JSON 路径（默认 eval/blind_questions.json）",
    )
    parser.add_argument(
        "--out",
        type=str,
        default=str(RESULTS_PATH),
        help="评测结果输出路径（默认 eval/results.json），例如 --out eval/blind_results_v1.json",
    )
    args = parser.parse_args()

    questions_path = Path(args.questions)
    out_path = Path(args.out)
    if not questions_path.exists():
        raise SystemExit(f"找不到题目文件：{questions_path}")
    questions = json.loads(questions_path.read_text(encoding="utf-8"))
    filtered = False
    if args.id:
        wanted = [x.strip() for x in args.id.split(",") if x.strip()]
        by_id = {q["id"]: q for q in questions}
        missing = [qid for qid in wanted if qid not in by_id]
        if missing:
            raise SystemExit(f"找不到题目：{', '.join(missing)}")
        questions = [by_id[qid] for qid in wanted]
        filtered = True
    if args.limit:
        questions = questions[: args.limit]
        filtered = True

    results = []
    for item in questions:
        result = run_one(item, verbose=args.verbose)
        results.append(result)
        if not args.verbose:
            mark = "✅" if result["passed"] else "❌"
            print(f"{mark} {result['id']}  {result['latency']}s")

    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    valid = sum(1 for r in results if r["sql_valid"])
    avg_steps = sum(r["steps"] for r in results) / total if total else 0
    avg_latency = sum(r["latency"] for r in results) / total if total else 0

    summary = {
        "total": total,
        "passed": passed,
        "accuracy": round(passed / total * 100, 1) if total else 0,
        "sql_valid_rate": round(valid / total * 100, 1) if total else 0,
        "avg_steps": round(avg_steps, 1),
        "avg_latency": round(avg_latency, 2),
        "total_tokens": sum(r["tokens"] for r in results),
    }

    print("\n" + "=" * 50)
    print(
        f"执行准确率：{summary['passed']}/{summary['total']}  ({summary['accuracy']}%)"
    )
    print(f"SQL 有效率：{valid}/{total}  ({summary['sql_valid_rate']}%)")
    print(f"平均步数  ：{summary['avg_steps']}")
    print(f"平均耗时  ：{summary['avg_latency']}s")
    print(f"总 token  ：{summary['total_tokens']}")
    print("=" * 50)

    if filtered and not args.save:
        print(f"本次是子集运行，未覆盖 {out_path}（加 --save 可保存）")
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(
                {"summary": summary, "results": results}, ensure_ascii=False, indent=2
            ),
            encoding="utf-8",
        )
        print(f"详细结果已写入：{out_path}")


if __name__ == "__main__":
    main()

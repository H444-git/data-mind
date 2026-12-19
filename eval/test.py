"""评测集质量校验：结构、分类覆盖、工具约束与参考 SQL 可执行性。"""

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.run_eval import CATEGORIES, DEFAULT_QUESTIONS, load_questions, validate_dataset  # noqa: E402


def main() -> None:
    questions = load_questions(DEFAULT_QUESTIONS)
    errors, references = validate_dataset(questions)

    if not 40 <= len(questions) <= 60:
        errors.append(f"评测题量应为 40~60，当前为 {len(questions)}")

    counts = Counter(item["category"] for item in questions)
    for category in CATEGORIES:
        if counts[category] < 8:
            errors.append(
                f"{category} 类题量不足 8 道，当前为 {counts[category]}"
            )

    print(f"题目总数：{len(questions)}")
    for category in CATEGORIES:
        print(f"  {category:<16} {counts[category]}")
    print(
        "参考 SQL：",
        f"{sum(1 for rows in references.values() if rows is not None)}"
        f"/{len(references)} 可执行且非空",
    )

    if errors:
        print("\n校验失败：")
        for error in errors:
            print(f"- {error}")
        raise SystemExit(1)

    print("\nOK：评测集结构、分类覆盖与全部参考 SQL 校验通过。")


if __name__ == "__main__":
    main()

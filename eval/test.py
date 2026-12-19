"""最小检查：逐条执行盲测题的参考 SQL，确认没有报错。

运行：
    .venv/Scripts/python.exe eval/test.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.db import execute_sql  # noqa: E402

QUESTIONS_PATH = Path(__file__).resolve().parent / "blind_questions.json"


def main() -> None:
    questions = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    for item in questions:
        result = execute_sql(item["reference_sql"])
        if "error" in result:
            print(f"FAIL {item['id']}: {result['error']}")
        else:
            print(f"OK   {item['id']}  rows={result.get('row_count')}")


if __name__ == "__main__":
    main()

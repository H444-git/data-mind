"""测试 /api/chat 的两轮会话。

运行（项目根目录）：
    .venv/Scripts/python.exe scripts/test_api.py

第一轮问排名，第二轮用同一个 session_id 问“那第二名呢？”，
能答出“运动”就说明多轮上下文生效了。
"""

import json
import sys
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
BASE = "http://127.0.0.1:8000"


def post(payload: dict) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"{BASE}/api/chat",
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print("HTTP", exc.code)
        print(exc.read().decode("utf-8"))
        raise


def main() -> None:
    first = post({"message": "上个月各品类销售额排名"})
    print("session_id:", first["session_id"])
    print("第一轮:", first["answer"][:200].replace("\n", " "))
    print()

    second = post(
        {"message": "那第二名呢？", "session_id": first["session_id"]}
    )
    print("第二轮:", second["answer"][:300].replace("\n", " "))


if __name__ == "__main__":
    main()

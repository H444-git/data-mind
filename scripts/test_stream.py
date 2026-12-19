"""测试 /api/chat/stream，绕开命令行中文编码问题。

运行（项目根目录）：
    .venv/Scripts/python.exe scripts/test_stream.py

会打印原始 SSE 文本，能看到 event: session / tool_start / tool_end / answer / done。
"""

import json
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
BASE = "http://127.0.0.1:8000"


def main() -> None:
    payload = {"message": "2026年各品类销售额排名"}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"{BASE}/api/chat/stream",
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )

    with urllib.request.urlopen(request, timeout=180) as response:
        print("status:", response.status)
        print("content-type:", response.headers.get("content-type"))
        print("-" * 40)
        while True:
            chunk = response.read(512)
            if not chunk:
                break
            sys.stdout.write(chunk.decode("utf-8", errors="replace"))
            sys.stdout.flush()
        print()


if __name__ == "__main__":
    main()

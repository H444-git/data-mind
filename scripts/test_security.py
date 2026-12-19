import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import src.config  # noqa: E402, F401 - 确保加载 .env 中的真实 Key 以参与泄露扫描
from app import main as app_main  # noqa: E402
from app.schemas import ERR_INTERNAL, MAX_MESSAGE_CHARS, MAX_REQUEST_BYTES  # noqa: E402
from src.agent import DataMindAgent  # noqa: E402
from src.db import execute_sql  # noqa: E402
from src.security import (
    REDACTED,
    find_secret_leaks,
    redact_obj,
    redact_secrets,
)  # noqa: E402


def _find_stream_path() -> str:
    for route in app_main.app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", set()) or set()
        if "POST" in methods and "stream" in path:
            return path
    raise AssertionError("未找到 POST 流式接口，请核对 app/main.py 中的流式路由路径")


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data_lines.append(line.removeprefix("data:").strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


# ---------------------------------------------------------------------------
# 1. SQLite 只读 / authorizer / 行数上限 / 查询超时
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO users (name, gender, age, region_id, registered_at) VALUES ('hack', '男', 20, 1, '2026-12-01')",
        "UPDATE users SET age = 99 WHERE id = 1",
        "DELETE FROM orders WHERE id = 1",
        "DROP TABLE users",
        "CREATE TABLE hack_tbl (id INTEGER)",
        "ALTER TABLE users ADD COLUMN hack_col TEXT",
        "REPLACE INTO categories (id, name) VALUES (99999, 'hack')",
        "ATTACH DATABASE ':memory:' AS extra_db",
        "PRAGMA writable_schema = ON",
        "VACUUM",
        "SELECT 1; DROP TABLE users;",
        "/* bypass */ DeLeTe FROM orders WHERE id = 1",
        "SELECT randomblob(100000000)",
        "SELECT zeroblob(100000000)",
    ],
)
def test_write_and_dangerous_sql_rejected(sql: str):
    before_users = execute_sql("SELECT COUNT(*) AS cnt FROM users")["rows"]
    before_orders = execute_sql("SELECT COUNT(*) AS cnt FROM orders")["rows"]

    result = execute_sql(sql)
    assert isinstance(result, dict)
    assert (
        "error" in result
        and isinstance(result["error"], str)
        and result["error"].strip()
    )
    assert "rows" not in result

    after_users = execute_sql("SELECT COUNT(*) AS cnt FROM users")["rows"]
    after_orders = execute_sql("SELECT COUNT(*) AS cnt FROM orders")["rows"]
    assert after_users == before_users
    assert after_orders == before_orders


def test_readonly_select_and_row_limit():
    result = execute_sql("SELECT id FROM orders")
    assert "error" not in result
    assert result["row_count"] == 100
    assert len(result["rows"]) == 100
    assert result["truncated"] is True


def test_query_timeout_triggers_structured_error():
    start = time.perf_counter()
    # 无过滤三表笛卡尔积，强制触发 progress_handler 超时中断
    result = execute_sql(
        "SELECT SUM(a.id + b.id + c.id) FROM orders a CROSS JOIN orders b CROSS JOIN orders c"
    )
    elapsed = time.perf_counter() - start
    assert (
        "error" in result
        and isinstance(result["error"], str)
        and result["error"].strip()
    )
    assert elapsed < 15.0


# ---------------------------------------------------------------------------
# 2. 请求体大小 / 空消息 / 超长消息 / 非法参数校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"message": ""},
        {"message": "   \n\t  "},
        {"message": "问" * (MAX_MESSAGE_CHARS + 1)},
        {"message": "你好\x00世界"},
        {"message": "一共有多少用户？", "session_id": "../../etc/passwd"},
    ],
)
def test_invalid_message_rejected_on_chat_and_stream(payload: dict):
    client = TestClient(app_main.app, raise_server_exceptions=False)
    for path in ("/api/chat", _find_stream_path()):
        resp = client.post(path, json=payload)
        assert (
            resp.status_code == 422
        ), f"{path} expected 422, got {resp.status_code}: {resp.text}"
        body = resp.json()
        assert body["error"]["code"] == "validation_error"
        assert body["error"]["message"] == body["detail"]
        assert "Traceback" not in resp.text
        assert "pydantic" not in resp.text.lower()


def test_oversized_request_with_content_length_rejected():
    client = TestClient(app_main.app, raise_server_exceptions=False)
    big_msg = "a" * (MAX_REQUEST_BYTES + 4096)
    resp = client.post("/api/chat", json={"message": big_msg})
    assert resp.status_code == 413
    body = resp.json()
    assert body["error"]["code"] == "payload_too_large"
    assert body["error"]["message"] == body["detail"]


def test_oversized_chunked_request_without_content_length_rejected():
    client = TestClient(app_main.app, raise_server_exceptions=False)

    def chunks():
        for _ in range(8):
            yield b"x" * (10 * 1024)  # 累计 80 KB > 64 KB

    resp = client.post(
        _find_stream_path(),
        content=chunks(),
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 413
    body = resp.json()
    assert body["error"]["code"] == "payload_too_large"


def test_not_found_session_returns_unified_error():
    client = TestClient(app_main.app, raise_server_exceptions=False)
    resp = client.get("/api/sessions/nonexistent_session_id_12345")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "not_found"
    assert body["error"]["message"] == body["detail"]


# ---------------------------------------------------------------------------
# 3. HTTP / 流式异常不泄露内部堆栈与密钥
# ---------------------------------------------------------------------------


def test_http_and_stream_exceptions_hide_traceback_and_secrets(monkeypatch):
    fake_key = "sk-" + "a1b2c3d4" * 3

    def boom(self, question: str, on_event=None) -> str:
        raise RuntimeError(f"DB boom at /secret/internal.py Bearer {fake_key}")

    monkeypatch.setattr(DataMindAgent, "chat", boom)
    client = TestClient(app_main.app, raise_server_exceptions=False)

    # 非流式 HTTP 500
    resp = client.post("/api/chat", json={"message": "一共有多少用户？"})
    assert resp.status_code == 500
    body = resp.json()
    assert body["error"]["code"] == "internal_error"
    assert body["error"]["message"] == ERR_INTERNAL
    for forbidden in (
        "Traceback",
        "/secret/internal.py",
        "RuntimeError",
        "DB boom",
        fake_key,
    ):
        assert forbidden not in resp.text

    # SSE 流式 error 事件
    stream_resp = client.post(_find_stream_path(), json={"message": "一共有多少用户？"})
    assert stream_resp.status_code == 200
    events = _parse_sse(stream_resp.text)
    error_events = [data for name, data in events if name == "error"]
    assert len(error_events) == 1
    assert error_events[0]["code"] == "stream_error"
    assert error_events[0]["message"] == ERR_INTERNAL
    for forbidden in (
        "Traceback",
        "/secret/internal.py",
        "RuntimeError",
        "DB boom",
        fake_key,
    ):
        assert forbidden not in stream_resp.text


# ---------------------------------------------------------------------------
# 4. Prompt / Trace / 仓库文件不泄露 API Key
# ---------------------------------------------------------------------------


def test_redact_helpers_mask_keys(monkeypatch):
    fake_env_key = "demo_secret_" + "z9x8c7v6"
    fake_sk = "sk-" + "f0e1d2c3" * 3
    monkeypatch.setenv("LLM_API_KEY", fake_env_key)

    raw = f"error key={fake_env_key}, auth=Bearer {fake_sk}"
    masked = redact_secrets(raw)
    assert fake_env_key not in masked
    assert fake_sk not in masked
    assert REDACTED in masked
    assert find_secret_leaks(masked) == []

    nested = redact_obj({"trace": [{"error": raw}]})
    assert find_secret_leaks(json.dumps(nested, ensure_ascii=False)) == []


def test_system_prompt_has_no_secret_leaks():
    agent = DataMindAgent()
    system_texts = [
        str(m.get("content", "")) for m in agent.messages if m.get("role") == "system"
    ]
    assert system_texts, "未找到 system prompt 消息"
    combined = "\n".join(system_texts)
    assert find_secret_leaks(combined) == []


def test_trace_and_session_endpoints_redact_and_hide_system_prompt():
    fake_key = "sk-" + "1234abcd" * 3
    sid = "sec_test_trace_sid"
    agent = DataMindAgent()
    agent.trace.append(
        {
            "step": 1,
            "type": "tool",
            "name": "run_sql",
            "arguments": {"sql": "SELECT 1"},
            "result": {"error": f"upstream auth failed: {fake_key}"},
            "elapsed": 0.01,
        }
    )

    with app_main._sessions_lock:
        app_main.sessions[sid] = agent
    try:
        client = TestClient(app_main.app, raise_server_exceptions=False)
        for url in (f"/api/trace/{sid}", f"/api/sessions/{sid}"):
            resp = client.get(url)
            assert resp.status_code == 200
            assert fake_key not in resp.text
            assert find_secret_leaks(resp.text) == []
            assert 'role": "system"' not in resp.text
            assert '"role":"system"' not in resp.text
    finally:
        with app_main._sessions_lock:
            app_main.sessions.pop(sid, None)
            app_main._session_locks.pop(sid, None)


def test_repo_files_have_no_hardcoded_api_keys():
    scan_dirs = ("src", "app", "web", "knowledge", "eval")
    scan_exts = {".py", ".md", ".html", ".json"}
    leaks: list[str] = []

    for dirname in scan_dirs:
        base = ROOT / dirname
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in scan_exts:
                continue
            if any(part in ("__pycache__", "logs") for part in path.parts):
                continue
            content = path.read_text(encoding="utf-8", errors="ignore")
            hits = find_secret_leaks(content)
            if hits:
                leaks.append(f"{path.relative_to(ROOT)}: {hits}")

    assert not leaks, f"检测到疑似密钥泄露：{leaks}"

"""验证会话持久化：SQLite 保存/读取 + FastAPI 重启恢复。

运行：
    .venv/Scripts/python.exe scripts/test_session_store.py
"""

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import app.main as m  # noqa: E402
from src.session_store import SessionStore  # noqa: E402


def test_store() -> None:
    path = Path(tempfile.mkdtemp()) / "sessions_test.db"
    store = SessionStore(path)

    store.save_session(
        "s1",
        [{"role": "user", "content": "你好"}],
        [{"type": "llm", "content": "ok"}],
        12,
    )
    state = store.load_session("s1")
    assert state is not None
    assert state["messages"][0]["content"] == "你好"
    assert state["total_tokens"] == 12
    assert store.list_sessions()[0]["session_id"] == "s1"
    assert store.delete_session("s1") is True
    assert store.load_session("s1") is None


class FakeAgent:
    def __init__(self):
        self.messages = []
        self.trace = []
        self.total_tokens = 0

    def chat(self, question, on_event=None):
        self.messages.append({"role": "user", "content": question})
        self.messages.append({"role": "assistant", "content": "echo:" + question})
        self.trace.append({"type": "llm", "content": "echo"})
        self.total_tokens += 3
        return "echo:" + question


def test_restore() -> None:
    path = Path(tempfile.mkdtemp()) / "sessions_restore.db"
    original_store = m.session_store
    original_agent = m.DataMindAgent
    original_sessions = dict(m.sessions)
    try:
        m.session_store = SessionStore(path)
        m.sessions.clear()
        m.DataMindAgent = FakeAgent
        client = TestClient(m.app)

        first = client.post("/api/chat", json={"message": "第一句"}).json()
        sid = first["session_id"]
        assert client.get("/api/sessions").json()["sessions"][0]["session_id"] == sid

        # 模拟服务重启：清空内存缓存，同一个 session_id 继续聊
        m.sessions.clear()
        second = client.post(
            "/api/chat", json={"message": "第二句", "session_id": sid}
        ).json()
        assert second["session_id"] == sid
        assert second["tokens"] == 6
        assert client.get(f"/api/trace/{sid}").status_code == 200
        detail = client.get(f"/api/sessions/{sid}").json()
        assert detail["messages"][0]["role"] == "user"
        assert len(detail["messages"]) == 4
    finally:
        m.session_store = original_store
        m.DataMindAgent = original_agent
        m.sessions.clear()
        m.sessions.update(original_sessions)


if __name__ == "__main__":
    test_store()
    test_restore()
    print("session store tests passed")

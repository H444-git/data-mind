"""会话持久化：把 Agent 的 messages / trace / total_tokens 存到 SQLite。

设计：
- 一个 session 一行，JSON 存 messages 和 trace；
- 写法用 UPSERT，同 session 覆盖最新状态；
- 每次操作独立连接，避免线程/进程共享连接的问题。
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing

from src.config import SESSION_DB_PATH
from src.security import redact_obj


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SessionStore:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_table()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_table(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    messages TEXT NOT NULL,
                    trace TEXT NOT NULL,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    message_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """)

    def save_session(
        self,
        session_id: str,
        messages: list[dict],
        trace: list[dict],
        total_tokens: int,
    ) -> None:
        now = _now()
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO sessions (
                    session_id, messages, trace, total_tokens,
                    message_count, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    messages = excluded.messages,
                    trace = excluded.trace,
                    total_tokens = excluded.total_tokens,
                    message_count = excluded.message_count,
                    updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    json.dumps(messages, ensure_ascii=False),
                    json.dumps(trace, ensure_ascii=False),
                    int(total_tokens or 0),
                    len(messages or []),
                    now,
                    now,
                ),
            )

    def save_agent(self, session_id: str, agent) -> None:
        """保存 DataMindAgent 实例的当前状态（写入前统一脱敏）。"""
        self.save_session(
            session_id,
            messages=redact_obj(agent.messages),
            trace=redact_obj(agent.trace),
            total_tokens=agent.total_tokens,
        )

    def load_session(self, session_id: str) -> dict | None:
        with closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "session_id": row["session_id"],
            "messages": json.loads(row["messages"]),
            "trace": json.loads(row["trace"]),
            "total_tokens": row["total_tokens"],
            "message_count": row["message_count"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_sessions(self, limit: int = 20) -> list[dict]:
        limit = max(1, min(int(limit), 100))
        with closing(self._connect()) as conn, conn:
            rows = conn.execute(
                """
                SELECT session_id, total_tokens, message_count, created_at, updated_at
                FROM sessions
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_session(self, session_id: str) -> bool:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "DELETE FROM sessions WHERE session_id = ?", (session_id,)
            )
            return cur.rowcount > 0


# 全局单例：app 使用，测试可以替换
session_store = SessionStore(SESSION_DB_PATH)

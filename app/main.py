import json
import queue
import threading
import uuid
import traceback
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from app.schemas import (
    ChatRequest,
    ChatResponse,
    ERR_INTERNAL,
    ERR_INVALID_REQUEST,
    ERR_PAYLOAD_TOO_LARGE,
    ERR_SESSION_NOT_FOUND,
    MAX_REQUEST_BYTES,
)
from src.agent_rewrite import AgentRewrite
from src.config import MODEL
from src.session_store import session_store
from src.logger_utils import logger
from src.security import redact_obj, redact_secrets

BASE_DIR = Path(__file__).resolve().parent.parent
_ALLOWED_VALIDATION_PREFIXES = ("问题", "输入", "会话标识")


class UTF8JSONResponse(JSONResponse):
    media_type = "application/json; charset=utf-8"


def error_payload(code: str, message: str) -> dict:
    """统一错误结构：同时保留 error 与 detail 兼容前端读取。"""
    return {
        "error": {"code": code, "message": message},
        "detail": message,
    }


class RequestSizeLimitMiddleware:
    """纯 ASGI 请求体大小限制：拦截 Content-Length 超限与 chunked 大包，不影响 SSE 响应流。"""

    def __init__(
        self,
        app: ASGIApp,
        max_bytes: int = MAX_REQUEST_BYTES,
        error_message: str = ERR_PAYLOAD_TOO_LARGE,
    ):
        self.app = app
        self.max_bytes = max_bytes
        self.error_message = error_message

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        raw_len = headers.get(b"content-length")
        if raw_len is not None:
            try:
                content_length = int(raw_len)
            except ValueError:
                await self._send_json(send, 400, "invalid_request", ERR_INVALID_REQUEST)
                return
            if content_length < 0:
                await self._send_json(send, 400, "invalid_request", ERR_INVALID_REQUEST)
                return
            if content_length > self.max_bytes:
                await self._send_json(
                    send, 413, "payload_too_large", self.error_message
                )
                return

        body_buf = bytearray()
        more_body = True
        while more_body:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body_buf.extend(message.get("body", b""))
            if len(body_buf) > self.max_bytes:
                await self._send_json(
                    send, 413, "payload_too_large", self.error_message
                )
                return
            more_body = message.get("more_body", False)

        delivered = False
        body_bytes = bytes(body_buf)

        async def replay_receive() -> dict:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {
                    "type": "http.request",
                    "body": body_bytes,
                    "more_body": False,
                }
            return await receive()

        await self.app(scope, replay_receive, send)

    @staticmethod
    async def _send_json(send: Send, status: int, code: str, message: str) -> None:
        payload = json.dumps(
            error_payload(code, message),
            ensure_ascii=False,
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(payload)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload, "more_body": False})


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        friendly = ERR_INVALID_REQUEST
        for err in exc.errors():
            cleaned = str(err.get("msg", "")).removeprefix("Value error, ").strip()
            if cleaned.startswith(_ALLOWED_VALIDATION_PREFIXES):
                friendly = cleaned
                break
        return JSONResponse(
            status_code=422,
            content=error_payload("validation_error", friendly),
        )

    @app.exception_handler(HTTPException)
    async def http_error_handler(request: Request, exc: HTTPException):
        if exc.status_code >= 500:
            code, message = "internal_error", ERR_INTERNAL
        elif exc.status_code == 404:
            code = "not_found"
            detail = exc.detail if isinstance(exc.detail, str) else ""
            message = (
                ERR_SESSION_NOT_FOUND if "会话" in detail else "请求的资源不存在。"
            )
        elif exc.status_code == 413:
            code, message = "payload_too_large", ERR_PAYLOAD_TOO_LARGE
        elif exc.status_code in (400, 422):
            code = "invalid_request"
            detail = exc.detail if isinstance(exc.detail, str) else ""
            message = (
                detail
                if detail.startswith(_ALLOWED_VALIDATION_PREFIXES)
                else ERR_INVALID_REQUEST
            )
        else:
            code, message = "http_error", ERR_INVALID_REQUEST
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(code, message),
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        logger.error(
            "unhandled error on %s\n%s",
            request.url.path,
            redact_secrets(traceback.format_exc()),
        )
        return JSONResponse(
            status_code=500,
            content=error_payload("internal_error", ERR_INTERNAL),
        )


app = FastAPI(title="DataMind API", default_response_class=UTF8JSONResponse)
app.add_middleware(RequestSizeLimitMiddleware, max_bytes=MAX_REQUEST_BYTES)
register_error_handlers(app)

sessions: dict[str, AgentRewrite] = {}  # {session_id: agent}
_sessions_lock = threading.Lock()
_session_locks: dict[str, threading.Lock] = {}


def get_session_lock(session_id: str) -> threading.Lock:
    with _sessions_lock:
        return _session_locks.setdefault(session_id, threading.Lock())


def get_or_create_session(session_id: str | None) -> tuple[str, AgentRewrite]:
    """查找或者新建会话；内存找不到时尝试从 SQLite 恢复。"""
    with _sessions_lock:
        if session_id and session_id in sessions:
            return session_id, sessions[session_id]

        if session_id:
            restored = load_agent_from_store(session_id)
            if restored is not None:
                sessions[session_id] = restored
                return session_id, restored

        new_id = uuid.uuid4().hex
        agent = AgentRewrite()
        sessions[new_id] = agent
        return new_id, agent


@app.get("/api/health")
def health():
    return {"status": "ok", "model": MODEL}


def save_agent_state(session_id: str, agent: AgentRewrite) -> None:
    """持久化会话；失败只记日志，不影响本次回答返回。"""
    try:
        session_store.save_agent(session_id, agent)
    except Exception:
        logger.warning("failed to persist session %s", session_id)


def load_agent_from_store(session_id: str) -> AgentRewrite | None:
    """从 SQLite 恢复会话；没有记录返回 None。"""
    state = session_store.load_session(session_id)
    if state is None:
        return None
    agent = AgentRewrite()
    agent.messages = state["messages"]
    agent.trace = state["trace"]
    agent.total_tokens = state["total_tokens"]
    return agent


# 非流式对话接口 + 会话管理
@app.post("/api/chat")
def chat(question: ChatRequest):
    """非流式输出"""
    sid, agent = get_or_create_session(question.session_id)
    with get_session_lock(sid):
        try:
            answer = agent.chat(question.message)
        except Exception:
            logger.error(
                "chat failed for session %s\n%s",
                sid,
                redact_secrets(traceback.format_exc()),
            )
            raise HTTPException(status_code=500, detail=ERR_INTERNAL)

        save_agent_state(sid, agent)
        tokens = agent.total_tokens
        trace = redact_obj(list(agent.trace))

    return ChatResponse(
        session_id=sid,
        answer=redact_secrets(answer),
        tokens=tokens,
        trace=trace,
    )


def sse(event: str, data: dict) -> str:
    """流式输出的数据格式"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def run_agent_in_background(question: ChatRequest, q: queue.Queue):
    """新线程里执行的函数；异常时仅记录脱敏堆栈，SSE 统一推送友好错误。"""
    try:
        sid, agent = get_or_create_session(question.session_id)
        q.put(sse("session", {"session_id": sid}))

        def on_event(kind, name, payload):
            q.put(sse(kind, {"name": name, "payload": redact_obj(payload)}))

        with get_session_lock(sid):
            answer = agent.chat(question.message, on_event=on_event)
            save_agent_state(sid, agent)
            tokens = agent.total_tokens

        q.put(sse("answer", {"content": redact_secrets(answer)}))
        q.put(sse("done", {"tokens": tokens}))
    except Exception:
        logger.error(
            "chat stream failed\n%s",
            redact_secrets(traceback.format_exc()),
        )
        q.put(sse("error", {"code": "stream_error", "message": ERR_INTERNAL}))
    finally:
        q.put(None)


@app.post("/api/chat/stream")
def stream_chat(question: ChatRequest):
    """流式输出"""
    headers = {
        "Cache-Control": "no-cache",  # 防浏览器和中间 CDN 缓存
        "X-Accel-Buffering": "no",  # 防 Nginx 缓冲 SSE 数据
    }

    q = queue.Queue()
    thread = threading.Thread(
        target=run_agent_in_background, args=(question, q), daemon=True
    )
    thread.start()

    def generate():
        while True:
            chunk = q.get()
            if chunk is None:
                break
            yield chunk

    return StreamingResponse(
        generate(), media_type="text/event-stream", headers=headers
    )


@app.get("/api/trace/{session_id}")
def get_trace_by_session_id(session_id: str):
    """返回该会话的 trace；不暴露 system prompt 和完整历史。"""
    with _sessions_lock:
        agent = sessions.get(session_id)
        if agent is None:
            agent = load_agent_from_store(session_id)
            if agent is not None:
                sessions[session_id] = agent
    if agent is None:
        raise HTTPException(status_code=404, detail="会话不存在")

    with get_session_lock(session_id):
        return {
            "session_id": session_id,
            "trace": redact_obj(list(agent.trace)),
            "total_tokens": agent.total_tokens,
        }


@app.get("/api/sessions")
def list_sessions(limit: int = 20):
    """列出最近会话，供页面/调试查看持久化结果。"""
    try:
        return {"sessions": session_store.list_sessions(limit)}
    except Exception:
        logger.warning("failed to list sessions")
        raise HTTPException(status_code=500, detail="会话列表读取失败")


def public_messages(messages: list[dict]) -> list[dict]:
    """只返回页面上要显示的 user/assistant 文本，过滤 system、tool 和空内容。"""
    result = []
    for item in messages or []:
        role = item.get("role")
        content = item.get("content")
        if role in ("user", "assistant") and content:
            result.append({"role": role, "content": content})
    return result


@app.get("/api/sessions/{session_id}")
def get_session_detail(session_id: str):
    """返回会话的聊天记录和 trace，用于页面刷新后恢复。"""
    with _sessions_lock:
        agent = sessions.get(session_id)
    if agent is None:
        state = session_store.load_session(session_id)
        if state is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        messages = state["messages"]
        trace = state["trace"]
        total_tokens = state["total_tokens"]
    else:
        with get_session_lock(session_id):
            messages = list(agent.messages)
            trace = list(agent.trace)
            total_tokens = agent.total_tokens

    return {
        "session_id": session_id,
        "messages": redact_obj(public_messages(messages)),
        "trace": redact_obj(trace),
        "total_tokens": total_tokens,
    }


# 挂载前端页面（必须放在所有 /api 路由之后）
app.mount("/", StaticFiles(directory=str(BASE_DIR / "web"), html=True), name="web")

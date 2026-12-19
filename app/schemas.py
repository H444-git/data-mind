import re
from typing import Optional
from pydantic import BaseModel, Field, field_validator

MAX_MESSAGE_CHARS = 2000
MAX_SESSION_ID_LEN = 64
MAX_REQUEST_BYTES = 64 * 1024  # 2000 个汉字约 6 KB，64 KB 留足 JSON 包装余量

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")

ERR_EMPTY_MESSAGE = "问题不能为空，请输入你想查询的内容。"
ERR_MESSAGE_TOO_LONG = f"问题过长，请精简至 {MAX_MESSAGE_CHARS} 字以内后重试。"
ERR_NULL_BYTE = "输入包含不支持的空字符，请修改后重试。"
ERR_INVALID_SESSION_ID = "会话标识格式不正确，请刷新页面或发起新会话。"
ERR_PAYLOAD_TOO_LARGE = "请求内容过大，请精简后重试。"
ERR_INVALID_REQUEST = "请求格式不正确，请检查输入后重试。"
ERR_SESSION_NOT_FOUND = "会话不存在或已过期，请发起新会话。"
ERR_INTERNAL = "服务暂时遇到问题，请稍后重试。"


class ChatRequest(BaseModel):
    message: str = Field(..., description="用户输入的自然语言问题")
    session_id: Optional[str] = Field(default=None, description="可选会话 ID")

    @field_validator("message")
    @classmethod
    def validate_message_field(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError(ERR_EMPTY_MESSAGE)
        if "\x00" in cleaned:
            raise ValueError(ERR_NULL_BYTE)
        if len(cleaned) > MAX_MESSAGE_CHARS:
            raise ValueError(ERR_MESSAGE_TOO_LONG)
        return cleaned

    @field_validator("session_id")
    @classmethod
    def validate_session_id_field(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > MAX_SESSION_ID_LEN or not _SESSION_ID_RE.match(cleaned):
            raise ValueError(ERR_INVALID_SESSION_ID)
        return cleaned


class ChatResponse(BaseModel):
    session_id: str
    answer: str
    tokens: int
    trace: list[dict] = Field(default_factory=list)

import os
import re
from typing import Any

REDACTED = "[REDACTED]"

_KEY_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"),
)


def _known_secret_values() -> list[str]:
    """收集环境变量中的敏感密钥值（按长度降序，避免短串误截长串）。"""
    secrets: list[str] = []
    for env_name, env_val in os.environ.items():
        upper = env_name.upper()
        if any(tag in upper for tag in ("API_KEY", "SECRET", "ACCESS_TOKEN")):
            val = (env_val or "").strip()
            if len(val) >= 8:
                secrets.append(val)
    return sorted(set(secrets), key=len, reverse=True)


def redact_secrets(text: str) -> str:
    """将文本中的已知环境变量密钥与常见 sk-/Bearer 模式脱敏。"""
    if not text:
        return text
    masked = text
    for secret in _known_secret_values():
        if secret in masked:
            masked = masked.replace(secret, REDACTED)
    masked = _KEY_PATTERNS[0].sub(rf"\1{REDACTED}", masked)
    masked = _KEY_PATTERNS[1].sub(REDACTED, masked)
    return masked


def redact_obj(obj: Any) -> Any:
    """递归脱敏 dict / list / tuple / str，用于写入 trace 或返回接口前兜底。"""
    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, dict):
        return {k: redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(redact_obj(v) for v in obj)
    return obj


def find_secret_leaks(text: str) -> list[str]:
    """检测文本中是否包含已知密钥或典型 API Key 模式，仅返回命中类型（不返回明文）。"""
    if not text:
        return []
    hits: list[str] = []
    for secret in _known_secret_values():
        if secret in text:
            hits.append("env_secret")
            break
    if _KEY_PATTERNS[0].search(text):
        hits.append("bearer_token")
    if _KEY_PATTERNS[1].search(text):
        hits.append("sk_key")
    return hits

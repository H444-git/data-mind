"""项目配置：统一从 .env 读取。"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# Windows 终端默认 GBK，强制 UTF-8，避免中文输出乱码
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# 通用大模型配置（兼容旧的 DEEPSEEK_* 变量名）
API_KEY = (os.getenv("LLM_API_KEY") or os.getenv("DEEPSEEK_API_KEY", "")).strip()
BASE_URL = (
    os.getenv("LLM_BASE_URL")
    or os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
).strip()
MODEL = os.getenv("MODEL", "deepseek-chat").strip()

# 兼容旧代码/旧配置
DEEPSEEK_API_KEY = API_KEY
DEEPSEEK_BASE_URL = BASE_URL

_db_path = Path(os.getenv("DB_PATH", "data/ecommerce.db"))
DB_PATH = _db_path if _db_path.is_absolute() else BASE_DIR / _db_path

_session_db_path = Path(os.getenv("SESSION_DB_PATH", "data/sessions.db"))
SESSION_DB_PATH = (
    _session_db_path if _session_db_path.is_absolute() else BASE_DIR / _session_db_path
)

MAX_STEPS = int(os.getenv("MAX_STEPS", "8"))
MAX_ROWS = int(os.getenv("MAX_ROWS", "100"))

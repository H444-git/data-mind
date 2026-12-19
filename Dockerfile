FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FASTEMBED_CACHE_PATH=/app/models/fastembed \
    HF_HOME=/app/models/fastembed/hf \
    HF_HUB_DISABLE_SYMLINKS_WARNING=1

WORKDIR /app

# faiss-cpu / onnxruntime 在精简镜像上运行可能需要 OpenMP 动态库
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# 合并安装依赖，统一解析版本约束并最大化 Docker 层缓存
COPY requirements.txt requirements-rag.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-rag.txt

# 仅拷贝运行必需目录，避免把 .env、本地数据库或测试文件打进镜像
COPY src/ ./src/
COPY app/ ./app/
COPY web/ ./web/
COPY knowledge/ ./knowledge/
COPY data/build_db.py ./data/build_db.py

RUN mkdir -p /app/data /app/models/fastembed /app/src/logs

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1

CMD ["sh", "-c", "mkdir -p /app/data /app/models/fastembed /app/src/logs && ([ -f /app/data/ecommerce.db ] || python data/build_db.py) && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
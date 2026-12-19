# DataMind 架构说明

DataMind 是一个面向 SQLite 的 Agentic Text-to-SQL 服务。用户用自然语言提问，Agent 通过工具检索业务口径、确认表结构、生成并执行只读 SQL，最终返回中文分析和可追踪的执行轨迹。

## 设计目标

- **结果可追溯**：每次 LLM 决策与工具调用都进入 Trace，错误以结构化结果回传给模型。
- **数据库只读**：所有查询经过同一安全边界，模型不能借由 SQL 修改数据。
- **业务口径可扩展**：知识库与 Schema 检索均从本地 Markdown / 元数据构建，不把全部说明硬塞进 Prompt。
- **多入口复用**：CLI、Web/API、评测脚本和 MCP Server 共用同一套工具与数据库安全层。
- **状态可恢复**：会话历史、Trace 与 Token 计数持久化到 SQLite，异常时回滚当前轮。

## 组件划分

| 层 | 位置 | 职责 |
|---|---|---|
| 入口层 | `src/main.py`、`app/main.py`、`src/mcp_server.py` | CLI、FastAPI/SSE、MCP stdio / Streamable HTTP |
| Agent 核心 | `src/agent.py` | `DataMindAgent` 的 ReAct 循环、Trace、事件回调、异常回滚 |
| 工具层 | `src/tools.py` | 7 个工具 Schema、参数解析与分发 |
| 数据与检索 | `src/db.py`、`src/knowledge.py`、`src/schema_search.py` | 只读 SQLite、业务知识 RAG、Schema 字段级混合检索 |
| 状态与安全 | `src/session_store.py`、`src/security.py`、`app/schemas.py` | 会话持久化、密钥脱敏、输入校验与错误隔离 |
| 评测 | `eval/run_eval.py` | 多轮任务成功率、Token、延迟和失败分类 |

## Agent 核心循环

`DataMindAgent.chat()` 把一次用户请求拆成有限轮“LLM 决策 -> 工具调用 -> 观察结果”：

1. 每轮保存 `messages`、`trace`、`total_tokens` 快照。
2. LLM 返回一个或多个 `tool_calls`；Agent 按顺序执行并把结果写入 `role=tool` 消息。
3. 工具参数不是合法 JSON 对象时，不执行工具，而是把明确错误回传给模型并允许下一轮修正。
4. 工具异常由工具层转为 `{"error": ...}`，模型可据此重试 SQL 或更换工具。
5. 达到 `MAX_STEPS`（默认 8）后停止，避免无限工具循环。
6. LLM 调用或工具执行抛出未捕获异常时，本次用户消息、assistant/tool 消息、Trace 和 Token 全部原位回滚，避免半截 `tool_calls` 污染后续会话。

`DataMindAgent` 支持注入 `completion_fn` 与 `tool_executor`，因此核心循环可以完全离线 mock，不依赖真实 LLM API。

## 工具集

| 工具 | 用途 | 底层能力 |
|---|---|---|
| `list_tables` | 列出表、行数和业务说明 | 只读 SQLite 元数据 |
| `describe_table` | 查看字段、类型、主键和示例值 | 只读 SQLite |
| `sample_rows` | 查看最多 20 行样例 | 只读 SQLite |
| `search_schema` | 自然语言找相关表和字段 | 向量 + 关键词混合检索 |
| `run_sql` | 执行只读 `SELECT` / `WITH` | authorizer + 超时 + 行数限制 |
| `generate_chart` | 查询并生成图表配置 | `run_sql` 安全边界 |
| `search_knowledge` | 检索业务口径与 SQL 示例 | fastembed + FAISS |

数据类问题的最后一次工具调用必须是 `run_sql` 或 `generate_chart`。评测只认这个最终工具调用的结果，不会回退寻找更早的成功 SQL。

## RAG 与 Schema 混合检索

```mermaid
flowchart LR
    subgraph Entry["工具分发（src/tools.py）"]
        direction TB
        Q1["search_knowledge(query)"]
        Q2["search_schema(query)"]
    end

    BGE("共享向量模型<br/>BAAI/bge-small-zh-v1.5<br/>fastembed ONNX · 512 维 · ~90 MB<br/>_model_lock · encode_texts()")

    subgraph KB["业务知识 RAG（src/knowledge.py）"]
        direction LR
        Docs[("knowledge/*.md<br/>schema · glossary · examples")]
        Chunk["按标题切块<br/>过滤短导语 · 代码块整块保留"]
        FAISS["FAISS IndexFlatIP<br/>归一化内积 = 余弦相似度"]
        Docs --> Chunk --> FAISS
    end

    subgraph SS["Schema 混合检索（src/schema_search.py）"]
        direction LR
        Meta[("src/db.py<br/>TABLE_DESCRIPTIONS")]
        Split["字段级切分<br/>外键目标表摘要回填"]
        Fuse["混合打分与降级<br/>0.65 × 向量 + 0.35 × 关键词"]
        Meta --> Split --> Fuse
    end

    Out1["Top-K 口径与 SQL 示例"]
    Out2["字段命中 + 所属表<br/>hybrid · vector_only · keyword_fallback"]

    Q1 --> FAISS
    Q2 --> Fuse
    BGE -.->|"向量编码"| FAISS
    BGE -.->|"复用同一实例"| Fuse
    FAISS --> Out1
    Fuse --> Out2

    style Entry fill:#F8FAFC,stroke:#BAE6FD,stroke-width:1.5px
    style KB fill:#F0FDF4,stroke:#86EFAC,stroke-width:1.5px
    style SS fill:#EEF2FF,stroke:#A5B4FC,stroke-width:1.5px
```

### 业务知识检索

- 按 Markdown 标题切 section；含代码块且不超过 800 字的章节整块保留，避免截断 SQL 示例。
- 模型与索引均在首次检索时加载，`FASTEMBED_CACHE_PATH` 可指定缓存目录。
- 向量归一化后使用 `FAISS IndexFlatIP`，检索返回文本、来源文件、标题路径和余弦相似度。
- 模型初始化或检索失败时返回空结果，不阻塞 Agent 主流程。

### Schema 字段级检索

- 按顶层逗号切分字段定义，避免拆散字段注释里的逗号。
- 外键字段回填目标表摘要，例如 `users.region_id` 会关联到“地区表”。
- 关键词分按精确字段名、字段注释、外键摘要和表摘要分层加权。
- 向量可用时为 `hybrid` 或 `vector_only`；向量不可用时自动降级到 `keyword_fallback`。
- 知识库与 Schema 检索共享同一个 BGE 模型实例，避免重复加载约 90 MB 的 ONNX 模型。

## 安全边界

| 风险 | 防护 |
|---|---|
| 写操作、DDL、ATTACH、VACUUM、多语句 | SQLite `mode=ro` + `set_authorizer` 白名单，仅放行 SELECT / READ / FUNCTION / RECURSIVE |
| 慢查询 | `set_progress_handler` 限制 SQLite VM 指令数，超时返回结构化错误 |
| 大结果集 | `fetchmany(MAX_ROWS + 1)`，最多返回 100 行并标记 `truncated` |
| 过大请求体 | 纯 ASGI 中间件同时拦截 `Content-Length` 与 chunked 超限包，返回 HTTP 413 |
| 非法输入 | Pydantic 校验空消息、超长文本、空字节和非法 `session_id`，返回 HTTP 422 |
| 异常与密钥泄露 | HTTP/SSE 统一友好错误；日志、Trace、响应和持久化状态统一脱敏 |
| 前端 XSS | 表格与工具结果使用 `createElement` 和 `textContent` 渲染 |

## 会话持久化与并发

- `app/main.py` 使用全局 `_sessions_lock` 与每个会话独立的 `_session_locks[sid]`。
- 每轮对话结束后把 `messages`、`trace`、`total_tokens` 写入 `data/sessions.db`。
- 服务重启后，同一 `session_id` 可从 SQLite 恢复上下文和 Trace。
- 公共接口只返回 user/assistant 文本，不暴露 system prompt。

## MCP Server

`src/mcp_server.py` 使用官方 MCP Python SDK 暴露 6 个工具：

`list_tables`、`describe_table`、`sample_rows`、`search_schema`、`run_sql`、`search_knowledge`。

```bash
# 本地 MCP Host 默认使用 stdio
.venv/Scripts/python.exe -m src.mcp_server

# 远程部署使用 Streamable HTTP（默认仅监听 127.0.0.1）
.venv/Scripts/python.exe -m src.mcp_server --transport streamable-http --port 8001

# 跨主机访问需显式指定 --host 0.0.0.0，并自行通过反向代理提供鉴权与 TLS
# 该传输本身不带鉴权，不要直接暴露到公网
.venv/Scripts/python.exe -m src.mcp_server --transport streamable-http --host 0.0.0.0 --port 8001
```

stdio 客户端配置示例：

```json
{
  "mcpServers": {
    "datamind": {
      "command": "E:/My_Project/agent/data-mind/.venv/Scripts/python.exe",
      "args": ["-m", "src.mcp_server"],
      "cwd": "E:/My_Project/agent/data-mind"
    }
  }
}
```

MCP 与 Web/CLI 复用同一 `src/db.py` 安全层，因此协议入口变化不会绕过 SQL 只读约束。

## 部署

- `Dockerfile` 基于 `python:3.12-slim`，安装 `requirements.txt` 与 `requirements-rag.txt`。
- 首次启动若数据库不存在，会运行 `data/build_db.py` 生成固定种子的演示库。
- `docker-compose.yml` 挂载 `data/`、`models/fastembed/`、`knowledge/` 和日志目录，模型缓存不会在重建镜像时丢失。
- FastAPI 提供 `/api/health` 健康检查，Web 静态页挂载在全部 `/api` 路由之后。

## 已知取舍

- `run_sql` 最多返回 100 行，分析类问题应使用聚合查询。
- 会话表暂未做自动过期清理。
- 多轮对话保留全部历史工具返回，长会话的 Token 成本会升高。
- `vector_only` 召回对很短的英文缩写和口语表达仍有限，Schema 检索保留了关键词融合与降级路径。

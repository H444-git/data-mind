# DataMind — Agentic Text-to-SQL 数据分析助手

DataMind 是一个面向 SQLite 的对话式数据分析 Agent。用户用自然语言提问后，Agent 会调用工具检索业务口径、确认表结构、执行只读 SQL、根据错误自纠，最后用中文总结结果，并保留完整的工具调用 Trace。

项目同时提供 CLI、FastAPI + SSE Web 服务、MCP Server 和可重复运行的评测集。

## 核心能力

- **手写 ReAct 循环**：`DataMindAgent` 执行多工具调用，支持非法 JSON 参数回传、工具报错重试、最大轮数保护和异常状态回滚。
- **只读 SQL 安全层**：SQLite `mode=ro`、`set_authorizer` 白名单、超时中断和 100 行截断，写操作与 DDL 统一拒绝。
- **RAG + Schema 混合检索**：业务口径使用 fastembed + FAISS；Schema 按字段切分，结合向量与分层关键词召回，可自动降级。
- **Web 与持久化**：SSE 实时展示工具时间线，会话、Trace 和 Token 计数落盘 SQLite，服务重启后可恢复。
- **标准化 MCP 工具**：通过官方 MCP Python SDK 暴露数据库查询与知识检索能力，支持 stdio 和 Streamable HTTP。
- **可量化评测**：48 道内部评测题覆盖 Text-to-SQL、RAG 口径、工具选择和报错恢复，多次运行并输出失败分类。

## 系统架构

```mermaid
flowchart TB
    User(["用户自然语言提问"])

    subgraph Entry["入口层"]
        direction LR
        API["FastAPI / SSE / Web<br/>请求校验 · 会话锁"]
        MCP["MCP Server<br/>stdio · Streamable HTTP"]
    end

    subgraph Loop["DataMindAgent 核心循环（src/agent.py）"]
        direction LR
        LLM["LLM 决策"] --> Call["工具调用"]
        Call --> Obs["观察结果 / 报错自纠"]
        Obs -->|"最多 8 轮 · 异常回滚"| LLM
    end

    subgraph Tools["工具层（src/tools.py · 7 个工具）"]
        direction LR
        T1["表结构自省<br/>list_tables · describe_table · sample_rows"]
        T2["语义与知识检索<br/>search_knowledge · search_schema"]
        T3["查询与可视化<br/>run_sql · generate_chart"]
    end

    subgraph Infra["底层能力与安全边界"]
        direction LR
        KB[("RAG 知识库<br/>src/knowledge.py<br/>fastembed + FAISS")]
        SS["Schema 混合检索<br/>src/schema_search.py<br/>共享模型 · 支持降级"]
        DB[("只读 SQLite<br/>src/db.py<br/>mode=ro · authorizer<br/>超时 · 100 行截断")]
        Store[("会话持久化<br/>data/sessions.db")]
        Sec["密钥脱敏<br/>src/security.py"]
    end

    Reply(["中文总结 · Markdown 表格 · Trace"])

    User --> API
    User --> MCP
    API --> Loop
    MCP --> Tools
    Loop <--> Tools
    T2 --> KB
    T2 --> SS
    KB -.->|"共享 BGE 模型"| SS
    T1 --> DB
    T3 --> DB
    API <--> Store
    Loop -.->|"日志 / Trace 脱敏"| Sec
    Loop --> Reply

    style Entry fill:#F8FAFC,stroke:#BAE6FD,stroke-width:1.5px
    style Loop fill:#FFFBEB,stroke:#FCD34D,stroke-width:1.5px
    style Tools fill:#F8FAFC,stroke:#CBD5E1,stroke-width:1.5px
    style Infra fill:#F8FAFC,stroke:#CBD5E1,stroke-width:1.5px
```

更详细的安全边界、检索流程、状态回滚和 MCP 配置见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## Demo

![DataMind Web 界面](docs/web.png)

Web 页面会实时展示工具调用轨迹、参数、耗时与查询结果；会话刷新后自动恢复，刷新或重启服务后可以继续同一会话。

```bash
.venv/Scripts/python.exe -m src.main --ask "2026 年各品类销售额排名"
```

## 核心指标

评测环境：`deepseek-chat`，固定种子电商库，48 道内部评测题 × 3 次，共 144 次尝试。

| 指标 | 结果 |
|---|---:|
| 任务成功率 | **131 / 144（91.0%）** |
| 逐题至少成功一次 | 45 / 48（93.8%） |
| 3 次全部成功 | 42 / 48（87.5%） |
| 平均 Token / 次 | 6,246.9 |
| 平均 / P95 延迟 | 1.592s / 2.519s |
| 自动化测试 | **48 passed** |

| 类别 | 通过 / 尝试 | 成功率 |
|---|---:|---:|
| Text-to-SQL | 45 / 48 | 93.8% |
| RAG 口径 | 29 / 36 | 80.6% |
| 工具选择 | 33 / 36 | 91.7% |
| 报错恢复 | 24 / 24 | 100.0% |

当前失败主要来自两处：RAG/工具选择题未按要求调用 `search_knowledge`（9 次：`r02`/`r08`/`r06` 共 6 次 + `s11` 3 次）、`r11` 检索后未按要求用 `run_sql` 返回表格（1 次），以及 `t09` 多返回了题目未要求的指标列（3 次）。完整口径和失败分析见 [docs/EVALUATION.md](docs/EVALUATION.md)。

## 快速开始

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt  # 包含基础运行、RAG 与 pytest；只用 requirements.txt 时 RAG 自动降级关键词检索
cp .env.example .env  # 填入 LLM_API_KEY

python data/build_db.py
python -m src.main --ask "一共有多少名用户？"
```

启动 Web 服务：

```bash
python -m uvicorn app.main:app --reload --port 8000
# 打开 http://127.0.0.1:8000
```

Docker 启动：

```bash
docker compose up -d --build
curl http://localhost:8000/api/health
```

## MCP Server

`src/mcp_server.py` 暴露 6 个只读工具：`list_tables`、`describe_table`、`sample_rows`、`search_schema`、`run_sql`、`search_knowledge`。

```bash
# 本地 Host 默认 stdio
python -m src.mcp_server

# 远程部署使用 Streamable HTTP（默认仅监听 127.0.0.1）
python -m src.mcp_server --transport streamable-http --port 8001

# 如需跨主机访问，显式指定 --host 0.0.0.0，并自行加反向代理 / 鉴权 / TLS
# 该传输本身不带鉴权，不要直接暴露到公网
python -m src.mcp_server --transport streamable-http --host 0.0.0.0 --port 8001
```

stdio 配置示例：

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

## 测试与评测

```bash
# 校验 48 道题与参考 SQL
python eval/test.py

# 运行完整评测（默认 48 题 × 3 次）
python eval/run_eval.py

# 运行全部自动化测试
python -m pytest scripts -q
```

评测脚本只接受本轮最后一次工具调用产出的查询结果，不会回退取中间探索 SQL。题目结构、指标定义和失败分类见 [docs/EVALUATION.md](docs/EVALUATION.md)。

## 项目结构

```text
data-mind/
├── app/                  # FastAPI、SSE、请求校验与错误隔离
├── data/                 # 固定种子演示库生成脚本（ecommerce.db 本地生成，不入库）
├── web/                  # 单页聊天界面
├── src/
│   ├── agent.py          # DataMindAgent ReAct 核心循环
│   ├── tools.py          # 7 个 Agent 工具与参数校验
│   ├── db.py             # 只读 SQLite 安全层
│   ├── knowledge.py      # 业务知识 RAG
│   ├── schema_search.py  # Schema 字段级混合检索
│   ├── mcp_server.py     # MCP Server
│   └── session_store.py  # 会话持久化
├── knowledge/            # Schema、业务口径与 SQL 示例
├── eval/                 # 48 题评测集、校验脚本与多次运行评测
├── scripts/              # 自动化测试（pytest）与需手动启动服务的接口验收脚本（test_api.py / test_stream.py）
├── docs/                 # 架构、评测文档与 Web 截图
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── requirements-rag.txt
└── requirements-dev.txt
```

## 已知限制

- 48 题属于内部回归评测，不等同于外部盲测或真实生产分布。
- `run_sql` 最多返回 100 行，大结果集需要聚合或分页。
- 会话表暂未自动过期清理；长对话会保留历史工具结果，Token 成本会上升。
- Schema 检索在完全无关键词命中的口语查询下仍受轻量级向量模型限制。

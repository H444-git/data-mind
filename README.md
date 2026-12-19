# DataMind — Agentic Text-to-SQL 数据分析助手

用自然语言问数据库问题，Agent 自己查业务口径与表结构、写 SQL、执行、报错自纠、生成图表配置，最后用中文总结。

这不是"套一层聊天框的 SQL 生成器"：核心是一个手写的 **ReAct 工具调用循环**，具备调用轨迹（Trace）、纵深安全防护与自动化测试、共享向量模型的 **RAG 知识检索 + Schema 字段级混合检索**、Docker 一键部署以及可量化的独立盲测集。

```
用户问题
   │
   ▼
┌────────────────────────────────────────────────┐
│  Web / API（app/main.py + app/schemas.py）     │
│  请求体限制 / 参数校验 / 统一错误 / 密钥脱敏   │
└────────────────────────────────────────────────┘
   │
   ▼
┌────────────────────────────────────────────────┐
│  Agent Loop（src/agent_rewrite.py / agent.py） │
│                                                │
│   LLM 决策 ──► 调用工具 ──► 观察结果 ──┐       │
│      ▲                                 │       │
│      └─────────────────────────────────┘       │
│       最多 8 轮，异常状态回滚 / 报错自纠       │
└────────────────────────────────────────────────┘
   │ 工具层（src/tools.py）
   ▼
list_tables / describe_table / sample_rows
search_schema / search_knowledge / run_sql / generate_chart
   │
   ├── RAG 知识库（src/knowledge.py）：fastembed + BGE-small-zh-v1.5 + FAISS（懒加载）
   ├── Schema 检索（src/schema_search.py）：复用同一模型，字段级向量 + 关键词混合（支持降级）
   ├── 安全脱敏（src/security.py）：环境变量密钥与 sk-/Bearer 模式脱敏
   └── SQLite 只读 URI + set_authorizer 白名单 + 超时与行数限制（src/db.py）
```

## 快速开始（本地运行）

```bash
# 1. 创建虚拟环境（建议）
python -m venv .venv
.venv/Scripts/activate        # Windows Git Bash（PowerShell 用 .venv\Scripts\Activate.ps1）
# source .venv/bin/activate   # macOS / Linux

# 2. 安装依赖
pip install -r requirements.txt
pip install -r requirements-rag.txt   # RAG 检索依赖（fastembed / faiss-cpu 等）

# 3. 配置 key
cp .env.example .env
# 编辑 .env，填入 LLM_API_KEY（DeepSeek）

# 4. 生成演示数据库
python data/build_db.py

# 5. 命令行对话 / 单次提问
python -m src.main
python -m src.main --ask "上个月各品类的销售额排名"

# 6. 跑盲测评测
python eval/run_eval.py --questions eval/blind_questions.json --out eval/blind_results_p1.json --verbose

# 7. 跑自动化安全与 Schema 检索测试
python -m pytest scripts/test_security.py scripts/test_schema_search.py -v
```

> 若不想在本地配置 Python 环境和 RAG 依赖，可直接跳到下方 **Docker 一键启动**。

## Docker 一键启动

容器内基于 `python:3.12-slim`（附加 `libgomp1`），同时安装 `requirements.txt` 与 `requirements-rag.txt`；若 `data/ecommerce.db` 不存在，首次启动时会自动运行 `data/build_db.py` 生成演示库，并以 `exec uvicorn app.main:app --host 0.0.0.0 --port 8000` 启动服务。

```bash
# 1. 准备环境变量（填入 LLM_API_KEY）
cp .env.example .env

# 2. 构建并后台启动
docker compose up -d --build

# 3. 查看状态与健康检查
docker compose ps
curl.exe -i http://localhost:8000/api/health   # macOS / Linux 用 curl
```

启动后访问 **http://localhost:8000** 即可使用 Web 界面。

### 持久化挂载说明

| 宿主机路径 | 容器路径 | 用途 |
|---|---|---|
| `./data` | `/app/data` | 业务演示库 `ecommerce.db` 与会话库 `sessions.db` |
| `./models/fastembed` | `/app/models/fastembed` | `BAAI/bge-small-zh-v1.5` ONNX 模型缓存（约 90.8 MB），重建镜像不重复下载 |
| `./knowledge`（只读） | `/app/knowledge` | 业务口径与示例文档，修改后 `docker compose restart` 生效 |
| `./src/logs` | `/app/src/logs` | FastAPI 运行日志 |

### 实测验证结果

- **构建与健康检查**：镜像首次构建耗时 **112.4s**；`.dockerignore` 隔离 `.venv`、`.env`、`models/`、本地 `.db` 与文档后，构建上下文仅 **199.90 KB**。容器正常进入 `healthy` 状态，`/api/health` 返回 HTTP `200` 及 `{"status":"ok","model":"deepseek-chat"}`。
- **模型缓存复用**：宿主机 `models/fastembed/` 挂载落盘 **7 个文件 / 95,222,204 字节（约 90.8 MB）**；容器内首次 `search_knowledge` 冷启动耗时 **1.512s**（与本地冷启动 `0.613s` 同为秒级，未触发重复下载）。
- **容器内多轮对话与 RAG 验收**（会话 `fbeccda61b524520a6bb878854a3ee99`）：

| 轮次 | 触发工具与耗时 | 返回结果（与盲测一致） | 累计 Token（本轮增量） |
|---|---|---|---|
| 第 1 轮（华东 AOV） | `search_knowledge`（1.512s）→ `search_schema`（0.016s）→ `run_sql`（0.042s） | `2372.45` | `9,379`（`+9,379`） |
| 第 2 轮（上半年 GMV/利润） | `run_sql`（0.042s） | `6215061.17` / `2365038.2` | `17,306`（`+7,927`） |
| 第 3 轮（毛利率最低品类） | `run_sql`（0.101s） | `图书` | `26,161`（`+8,855`） |

> 容器内 `search_knowledge` 召回分数（`0.7224` / `0.6521` / `0.6367` / `0.6347`）与本地盲测结果小数点后四位完全一致。Windows Docker Desktop 跨宿主机挂载 `./data` 会带来 SQLite I/O 延迟（容器内 `run_sql` 为 `0.042s~0.101s`，本地约 `0.002s~0.018s`），属挂载盘特性。

```bash
# 常用运维命令
docker compose logs -f datamind   # 查看实时日志
docker compose restart            # 重启服务
docker compose down               # 停止并移除容器（挂载数据与模型保留）
```

> 若在 Windows 挂载目录遇到符号链接相关报错，可将 `docker-compose.yml` 中的模型挂载改为 Docker 命名卷（如 `fastembed_cache:/app/models/fastembed`）。

## 目录结构

```
data-mind/
├── data/
│   ├── build_db.py                # 生成电商演示库（固定种子，可重复）
│   └── ecommerce.db               # 运行后生成，已 gitignore
├── src/
│   ├── config.py                  # 环境变量
│   ├── db.py                      # 只读连接 / set_authorizer / run_search_schema 入口
│   ├── tools.py                   # 7 个工具的 schema 与执行分发
│   ├── prompts.py                 # 系统提示词 + 业务口径
│   ├── knowledge.py               # RAG 知识检索：fastembed + BGE-small-zh + FAISS（共享模型）
│   ├── schema_search.py           # 字段级 Schema 混合检索（向量 + 分层关键词 + fallback）
│   ├── security.py                # 环境变量密钥与 sk-/Bearer 脱敏及泄露检测
│   ├── session_store.py           # 会话持久化：SQLite 保存 messages / trace
│   ├── logger_utils.py            # 日志工具
│   ├── agent.py                   # CLI 用 ReAct 循环
│   ├── agent_rewrite.py           # Web / Eval 用 ReAct 循环（带 on_event 回调与异常回滚）
│   ├── main.py                    # CLI 入口
│   └── logs/                      # 运行日志
├── knowledge/
│   ├── schema.md                  # 表结构 / 关系 / 查询约定
│   ├── glossary.md                # 客单价、环比、退款率等业务口径
│   └── examples.md                # 自然语言 -> SQL 示例
├── app/
│   ├── main.py                    # FastAPI 路由 / ASGI 请求限流 / 统一错误处理 / SSE / 并发锁
│   └── schemas.py                 # ChatRequest 参数校验 / 错误文案常量 / ChatResponse
├── web/
│   └── index.html                 # 单页聊天界面（防 XSS DOM 渲染）
├── scripts/
│   ├── test_security.py           # P1 安全自动化测试（27 用例）
│   └── test_schema_search.py      # P3 Schema 混合检索与降级测试（4 用例）
├── eval/
│   ├── blind_questions.json       # 12 道独立盲测题 + 参考 SQL
│   ├── blind_results_v1.json      # 初始盲测基线
│   ├── blind_results_p1.json      # 安全加固与最终修复后盲测回归结果
│   └── run_eval.py                # 执行准确率评测（支持 --questions / --out / --id）
├── Dockerfile
├── docker-compose.yml
├── .dockerignore
├── requirements.txt
└── requirements-rag.txt
```

## 已实现

- **手写 ReAct 循环**（不依赖 LangChain），最多 8 轮防死循环；`chat()` 入口保存 `messages` / `trace` / `total_tokens` 快照，中途异常原位回滚，避免未配对 `tool_calls` 污染后续会话
- **7 个工具**：`list_tables`、`describe_table`、`sample_rows`、`search_schema`、`run_sql`、`generate_chart`、`search_knowledge`
- **RAG 业务知识检索**：`knowledge/*.md` + `fastembed`（`BAAI/bge-small-zh-v1.5`）+ FAISS 向量索引，懒加载与双检锁；含代码块章节在 800 字内整块保留，防止截断 SQL 示例，并过滤仅含一级标题的简短导语块
- **Schema 字段级混合检索（P3）**：复用 `KnowledgeBase` 已加载的同一 ONNX 模型，按字段切分并回填外键目标表摘要，融合向量分与分层关键词分，支持 `hybrid` / `vector_only` / `keyword_fallback` 三态与无模型自动降级
- **纵深安全加固（P1）**：数据库 `mode=ro` 只读 URI + `set_authorizer` 权限白名单 + `set_progress_handler` 超时中断 + 100 行截断检测；API 侧纯 ASGI 请求体大小限制（`64 KB`）、参数校验、统一友好错误、SSE 异常不泄堆栈、日志与响应密钥脱敏
- **报错自纠**：工具错误以 `{"error": ...}` 回传给模型，模型读取报错后可修正 SQL 重试
- **并发与持久化**：全局 `_sessions_lock` + 单会话 `_session_locks[sid]` 双层锁保护并发请求；会话通过参数化 SQL（`UPSERT` 保留 `created_at`）落盘至 `data/sessions.db`，并用 `contextlib.closing` 显式关闭 `sqlite3` 连接
- **Web 端**：SSE 流式推送 + 刷新自动恢复历史与 Trace；Markdown 表格与工具结果使用 `createElement` + `textContent` 安全渲染（不拼接 `innerHTML`，防 XSS）
- **自动化测试与盲测评测**：`pytest` **31 条**（安全 **27** + Schema 检索 **4**）全绿，12 道独立盲测集 **12/12（100.0%）**

## Web 运行方式（本地）

前置步骤与“快速开始”相同，启动命令：

```bash
.venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8000
# 或：python -m uvicorn app.main:app --reload --port 8000

# 浏览器打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)
```

![Web 界面](docs/web.png)

> 会话会持久化到 `data/sessions.db`，刷新页面自动加载历史聊天记录和 trace；重启后可带原 `session_id` 继续；内存缓存和 SQLite 暂未做过期清理。

## RAG 与 Schema 混合检索

```
src/tools.py
  ├── search_knowledge(query) ──► src/knowledge.py ──► knowledge/{schema,glossary,examples}.md
  │                                    │  fastembed TextEmbedding（BGE-small-zh-v1.5，懒加载）
  │                                    │  FAISS IndexFlatIP（归一化后内积 = 余弦相似度）
  │                                    ▼  通过 _model_lock + encode_texts() 共享同一模型
  └── search_schema(query)    ──► src/schema_search.py ──► src/db.py (TABLE_DESCRIPTIONS)
                                          字段级切分 + 外键目标表摘要回填
                                          0.65 × 向量分 + 0.35 × 归一化关键词分（失败降级关键词）
```

### 1. 业务知识检索（`src/knowledge.py`）

- **切块策略**：先按 Markdown 标题切 section；若文件存在 `##`/`###` 子标题，跳过仅含 `#` 一级标题且正文不足 80 字的导语块；含 ```` ``` ```` 代码块的章节在 800 字内整块保留，其余按 400 字（重叠 60 字）切分
- **嵌入模型**：`BAAI/bge-small-zh-v1.5`（fastembed ONNX，512 维，约 90 MB，无需 torch），缓存目录 `models/fastembed/`（环境变量 `FASTEMBED_CACHE_PATH` 可覆盖）
- **冷/热启动实测**（来自本地盲测 Trace）：首次 `search_knowledge`（`b01`，含 ONNX 模型加载与建索引）耗时 **0.613s**，后续热检索（`b02`）降至 **0.007s**；初始化失败时不锁定 `_ready`，保留后续重试机会

### 2. Schema 字段级混合检索（`src/schema_search.py`，P3）

- **设计动机**：`users.region_id (关联regions.id)` 字面不含“地区”二字，且表级匹配会一次返回整表无关列。检索器按括号深度切分字段（避开 `'华东','西北'` 中的逗号），自动将外键回填为 `关联表地区表`，并分层加权：**精确字段名（3.0/2.5）> 直接字段注释（1.8）> 外键目标表摘要（1.3）> 表名/表摘要（1.2/0.8）**。
- **三态诊断标签 `mode`**：`hybrid`（向量可用 + 命中关键词）、`vector_only`（向量可用 + 关键词 0 命中）、`keyword_fallback`（模型不可用时自动降级）。
- **模型复用实测**：先加载 `knowledge` 耗时 **0.665s**，紧接着首次构建 Schema 字段向量并执行检索仅耗时 **0.071s**，未重复加载第二个 90 MB 模型。

### 3. `embed_text` 精简消融对比

去掉 `embed_text` 中重复的模板词（`｜所属表：` / `｜字段：` / `主键` / 英文外键原串，不影响关键词检索）并将 `mode` 拆出 `vector_only` 后，在相同工具入口下对比两条查询：

| 查询 | 维度 | 精简前（带模板词） | 精简后（去模板词） |
|---|---|---|---|
| **`用户地区相关字段`** | `mode` | `hybrid` | `hybrid` |
| | 字段 Top 3 | `users.region_id`, `regions.name`, `orders.user_id` | `users.region_id`, `regions.name`, `orders.user_id` |
| | 表分数与保留字段 | `users` **0.8194** (`region_id`) / `regions` **0.7113** (`name`, `id`) / `orders` **0.6184** (`user_id`) / 无关 `categories` **0.4045** | `users` **0.8000** (`region_id`) / `regions` **0.6815** (`name`) / `orders` **0.5602** (`user_id`) / 无关 `products` **0.3431** |
| | 反推纯向量差（`regions.name` vs Top 4 无关表） | `0.6328 - 0.6223` = **+0.0105** | `0.5869 - 0.5278` = **+0.0591**（提升 5.6 倍） |
| **`顾客住在哪个省份`** | `mode` | `hybrid`（关键词 0 命中时误标） | **`vector_only`**（如实标注） |
| | 字段 Top 3 | `orders.user_id`, `order_items.unit_price`, `orders.status` | **`regions.name`**, `orders.order_date`, `order_items.unit_price` |
| | 表排名与分数 | `orders` 0.4480 / `order_items` 0.4451 / `regions` 0.4368 / `users` 0.4144 | **`regions` 0.4261 (`name`)** / `orders` 0.4057 / `order_items` 0.3967 / `users` 0.3924 |

> 消融结论：去模板词后，无词面重合的口语查询成功把 `regions.name` 从第 3 张表（字段未进 Top 3）推到第 1 名，并拉开带关键词查询的纯向量底噪差距。但 `vector_only` 下前 4 张表分差依然较平（`0.4261~0.3924`，极差 `0.0337`），`users.region_id` 仍靠后；继续提升需要引入同义词映射或更强的嵌入/重排模型。

```bash
# 运行 Schema 检索测试（4 passed）
.venv/Scripts/python.exe -m pytest scripts/test_schema_search.py -v

# 验证 tools 分发入口
.venv/Scripts/python.exe -c "from src.tools import execute_tool; print(execute_tool('search_schema', {'query': '用户地区相关字段'}))"
```

## 安全加固与自动化测试（P1）

| 防护层 | 实现位置 | 说明 |
|---|---|---|
| SQL 只读与权限白名单 | `src/db.py` | `mode=ro` 只读 URI + `set_authorizer` 拒绝一切写/DDL/ATTACH/PRAGMA/VACUUM/多语句/注释绕过，统一返回结构化 `{"error": ...}` |
| 行数上限与超时 | `src/db.py` | `fetchmany(MAX_ROWS + 1)` 截断至 100 行并标记 `truncated`；`set_progress_handler`（`_MAX_VM_STEPS = 5_000_000`）中断慢查询 |
| 请求大小与输入校验 | `app/main.py` / `app/schemas.py` | 纯 ASGI `RequestSizeLimitMiddleware` 同时拦截 `Content-Length` 与 chunked 超限包（`64 KB` → HTTP `413`，不影响 SSE 流）；`ChatRequest` 拒绝空消息、空白、超长（`> 2000` 字）、空字节 `\x00` 与非法 `session_id`（HTTP `422`） |
| 错误统一与堆栈隔离 | `app/main.py` | 统一返回 `{"error": {"code": ..., "message": ...}, "detail": ...}`；HTTP 500 与 SSE `error` 事件均返回友好文案，不泄露内部 `Traceback` 或异常原文 |
| 密钥脱敏与防泄露 | `src/security.py` | 自动收集环境变量中的 `API_KEY` / `SECRET` / `ACCESS_TOKEN` 值并屏蔽 `sk-` / `Bearer` 模式；日志、Trace、接口返回及会话恢复均脱敏且不暴露 `system` 消息 |
| 前端防 XSS | `web/index.html` | 回答 Markdown 表格与工具结果使用 `createElement` + `textContent` 渲染 |

### 验收结果

- **安全测试**：`.venv/Scripts/python.exe -m pytest scripts/test_security.py -v` → **`27 passed in 1.43s`**（覆盖 12 类写/危险 SQL 拒绝且表行数不变、100 行截断、笛卡尔积超时、422/413/404 校验、HTTP/SSE 异常隔离、Prompt/Trace/仓库硬编码 Key 扫描）
- **运行时产物审计**：扫描 `data\sessions.db`、`src\logs\fastapi_run.log`、`src\logs\fastapi_run.log.2026-12-18` 密钥命中结果均为 `[]`
- **参考 SQL 校验**：12 道盲测参考 SQL 全部可执行无报错（12/12 `OK`）

```bash
# 运行全部安全测试
.venv/Scripts/python.exe -m pytest scripts/test_security.py -v

# 审计运行时产物（仅打印文件名与命中类型，不输出明文）
.venv/Scripts/python.exe -c "import src.config, pathlib; from src.security import find_secret_leaks; targets=[pathlib.Path('data/sessions.db'), *pathlib.Path('src/logs').glob('*')]; [print(p, find_secret_leaks(p.read_bytes().decode('utf-8','ignore'))) for p in targets if p.is_file()]"
```

## 评测

早期内部题集（30/35 题）因存在重复题且与 `examples.md` 重合度较高，已移除；现采用 **12 道独立盲测题**（`eval/blind_questions.json`：简单 2 / 中等 5 / 困难 5），逐题比对参考 SQL 与 Agent 最后一次成功 `run_sql` 的结果集。

```bash
# 跑全量盲测回归
.venv/Scripts/python.exe eval/run_eval.py --questions eval/blind_questions.json --out eval/blind_results_p1.json --verbose

# 只跑指定题（默认不覆盖输出文件；如需写入请加 --save）
.venv/Scripts/python.exe eval/run_eval.py --questions eval/blind_questions.json --id b01,b02,b11 --verbose
```

### 盲测结果对比（`v1` vs `p1`）

| 指标 | `eval/blind_results_v1.json` | `eval/blind_results_p1.json` | 变化 |
|---|---|---|---|
| 执行准确率 | **12/12（100.0%）** | **12/12（100.0%）** | 持平 |
| SQL 有效率 | **12/12（100.0%）** | **12/12（100.0%）** | 持平 |
| 平均步数（总步数） | 2.2（26 步） | **2.1（25 步）** | -0.1 |
| 平均耗时 | 1.71s | **1.64s** | -0.07s |
| 总 Token（题均） | 69,561（5,797） | **66,637（5,553）** | -2,924 |

### Trace 典型观察

- **CTE 稳定性与报错自愈（`b11`）**：最新 `v1`（2 步，5,374 tokens）和 `p1`（2 步，5,384 tokens）中，Agent 第 1 步都直接写出了正确的 `WITH m AS (...)`；早期运行记录里还出现过第 1 步在 `HAVING` 误用列别名触发 `no such column: monthly`、第 2 步读错误后自动改写自愈（3 步，8,628 tokens）的轨迹，可作为面试中的报错自纠案例。
- **防漏零边界写法（`b12`）**：`p1` 拆成 `u`（2026 注册用户）与 `spend` 两个 CTE 后用 `LEFT JOIN spend` 并以 `COUNT(DISTINCT u.id)` 作分母，避免漏掉未下单用户。
- **纯向量检索弱点（`b02`）**：搜 `"GMV 口径 利润"` 时，`glossary.md` 的 `销售额 / GMV`（`0.5728`）排第 2，低于同文档无关的 `利润`（`0.5901`），而无关示例 `2026 年每个月的销售额趋势`（`0.5610`）也挤进前 3，为后续接入 **BM25 + RRF 混合检索** 提供了直接证据。

> 评测说明：`b01~b12` 中多数题目在题干里明确给出了计算口径，因此该套结果主要验证 Text-to-SQL 正确性、自愈能力与安全加固不回归；不含公式提示的纯术语/缩写 RAG 压测题集将在下一轮补充。

## 路线图

| 阶段 | 目标 | 状态 / 验收 |
|---|---|---|
| 第 1 周 | CLI + 手写 ReAct 循环 + 初版评测集 | 已完成 |
| 第 2 周 | FastAPI + SSE 流式 + 单页聊天界面 | 已完成 |
| 第 3 周 | Trace 持久化 + RAG 检索 + 并发/回滚加固 + 独立盲测 | 已完成（12/12） |
| P1 | 安全加固与自动化测试 + 运行时密钥审计 | 已完成（27/27 passed，盲测 12/12 不回归） |
| 部署 | Dockerfile / Compose + 模型缓存持久化 + 容器验收 | 已完成（`healthy`，`/api/health` 200，对话与 RAG 一致） |
| P3 | Schema 字段级向量 + 关键词混合检索与消融 | 已完成（4/4 passed，`regions.name` 口语查询升至 #1） |
| 下一步 | BM25+RRF 混合检索 + RAG 专项压测 + 历史 Tool JSON 裁剪 | 待做 |

## 面试可以讲什么

- **为什么手写循环而不用 LangChain**：链路透明可控，便于实现异常状态快照回滚、双层会话锁和精确到工具步的 Trace。
- **纵深安全与可验证测试**：SQLite `mode=ro` + `set_authorizer` + `progress_handler` 超时 + 100 行截断；纯 ASGI 限流不缓冲 SSE；脱敏机制配合 `scripts/test_security.py`（27 条）与运行时产物扫描闭环验证。
- **工具设计与自纠**：结构化错误透传给模型，可直接结合 `b11` 的 `no such column` → CTE 自愈案例讲解。
- **工程化部署与容器性能意识**：90.8 MB ONNX 模型宿主机挂载复用、构建上下文压缩至 199.90 KB、识别并量化 Docker Desktop for Windows 挂载盘 SQLite I/O 开销。
- **量化消融与诚实评估**：主动下线存在示例重合的旧题集并改用盲测集；用 Trace 量化冷/热启动（`0.613s` → `0.007s`）、`b02` 英文缩写 `GMV` 纯向量召回被同文档其他片段挤占，以及 P3 精简 `embed_text` 前后纯向量底噪差距拉大 5.6 倍的实测数据与剩余天花板。

## 后续优化方向

1. **BM25 + RRF 混合检索**：针对 `b02` 暴露的英文缩写（`GMV` / `AOV`）向量召回倒挂问题做消融对比。
2. **补充 RAG 专项盲测集**：新增不给公式括号的隐式口径题（区分整体退款率 vs 各品类去重退款率、`GMV`、`AOV`、利润等），独立衡量召回率与重搜次数。
3. **裁剪多轮历史 Tool 返回**：容器实测中第 2、3 轮仅调用 `run_sql`，单轮 Token 增量仍达 `+7,927` / `+8,855`（主要因第 1 轮大段知识/Schema JSON 滞留历史），可通过压缩或摘录旧工具结果显著降本。
4. **显式 `submit_final_sql` 与动态日期约束**：减少复杂探索后取错 SQL 的风险，并引导涉及“最新月份/上个月”的 SQL 避免硬编码月份（如 `b05`）。
5. **前端小修与会话治理**：仅首次会话打印“会话已创建”（避免后续轮次重复提示）；增加 `sessions` 内存缓存与 `data/sessions.db` 过期清理；统一 CLI 与 Web Agent 实现。
6. **接入 MCP Server 与同义词扩展**：暴露核心查询工具为 MCP，并为 `schema_search.py` 接入 `SCHEMA_SYNONYMS` 进一步改善 `vector_only` 召回。

## 已知限制

- `run_sql` 结果最多 100 行，大结果集需要聚合或分页。
- 评测取“最后一次成功 `run_sql`”，复杂探索后可能取到中间验证 SQL；后续可加显式 `submit_final_sql`。
- `search_knowledge` 纯向量检索对英文缩写敏感（见 `b02`），且模型偶尔在 `step 1` 并行调用 `search_knowledge` 与 `run_sql`（口径反直觉时易多跑一轮）。
- `search_schema` 在完全无关键词命中的口语查询（`vector_only`）下，受限于轻量级 `bge-small-zh-v1.5`，前 4 张表分差较平（`0.4261~0.3924`），非第 1 名表会保留较多列。
- 涉及“最新月份”的查询中，模型有时会先查 `MAX(order_date)` 再在最终 SQL 硬编码具体月份（如 `b05`）。
- 多轮对话保留全部历史工具返回 JSON，会持续抬高后续轮次的 Token 增量。
- 当前演示库中 300 名合成用户均有已支付订单，`b12` 的 `LEFT JOIN` 防漏零逻辑是通过人工核查 Trace SQL 确认的，而非仅靠数值差异。
- 图表工具只输出配置，CLI 不渲染；`sessions` 内存缓存和 `data/sessions.db` 暂未做过期清理；Windows Docker Desktop 挂载 `./data` 存在额外 SQLite I/O 延迟。
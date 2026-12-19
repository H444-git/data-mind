# 第二阶段任务清单（Week 3–4）

> 当前已完成：CLI ReAct、7 个工具、FastAPI + SSE + 单页聊天界面、fastembed BGE-small-zh + FAISS RAG、12 道盲测 12/12、会话持久化、P1 安全加固、P2 Docker 部署、P3 Schema 字段级混合检索。
> 目标：从"能演示"推进到"可持久化、可部署、可讲述"。

## 当前状态

- `eval/blind_questions.json` 12 道盲测题，最近全量 **12/12（100%）**
- RAG 已迁移到 `fastembed + BAAI/bge-small-zh-v1.5 + FAISS`，模型缓存在 `models/fastembed/`
- Web 端已有实时工具调用时间线、表格渲染、错误兜底
- 自动化测试 `pytest` 31 条全绿（安全 27 + Schema 检索 4）
- Docker 容器已实测 `healthy`，对话与 RAG 结果与本地一致
- 尚未处理：MCP、完整录屏/博客、投递

## P0 会话持久化 + Trace 可追溯（已完成）

> 之前约定第 3 周提醒：把会话从进程内存的 `sessions` 字典落到 SQLite，类似 `/resume`。

**目标**

- 新增 `src/session_store.py`，用 SQLite 保存每个 session 的 `messages / trace / total_tokens`
- 服务重启后，带着原来的 `session_id` 继续对话能恢复上下文
- `GET /api/trace/{session_id}` 重启后仍能查到 trace
- 新增 `GET /api/sessions` 列出最近会话（id、更新时间、消息数、token）

**验收**

- [x] 聊两轮后重启 uvicorn，同一 `session_id` 继续提问能记住上下文
- [x] 刷新页面自动加载历史聊天记录和 trace
- [x] 重启后 `/api/trace/{session_id}` 返回之前的 trace
- [x] `/api/sessions` 能看到会话列表
- [x] 不破坏现有 SSE 事件和评测脚本
- [x] 有单元测试/脚本验证保存与恢复（`scripts/test_session_store.py`）

## P1 安全加固与测试（已完成）

- 只读 SQL、authorizer、行数上限、查询超时已有，补自动化测试覆盖 INSERT/UPDATE/DELETE/DROP 被拒
- 校验请求大小、空消息、超长消息
- 流式异常不泄露内部堆栈
- 错误事件与 HTTP 错误统一为友好文案
- 检查 prompt/trace 不泄露 API key

**验收**

- [x] 写操作全部被拒，返回结构化 error
- [x] 关键安全路径有脚本或 pytest 覆盖（`scripts/test_security.py` 27 passed）
- [x] 12 道盲测不回归（参考 SQL 与全量评测均通过）

## P2 Docker 部署（已完成）

- 新增 `Dockerfile`、`docker-compose.yml`、`.dockerignore`
- 镜像安装 `requirements.txt` 与 `requirements-rag.txt`，启动 `uvicorn app.main:app --host 0.0.0.0 --port 8000`
- 处理模型缓存/数据目录挂载，避免每次重建都下载 90MB 模型
- README 增加一键启动章节

**验收**

- [x] `docker compose up` 后访问 `http://localhost:8000`
- [x] `/api/health` 正常
- [x] 聊天和 RAG 检索正常

## P3 schema 向量检索融合（可选，已完成）

- 目前 `search_schema` 还是关键词匹配，`search_knowledge` 已经是向量检索
- 可把表结构描述也纳入 fastembed 检索，保留关键词 fallback
- 目标：问"用户地区相关字段"能稳定找到 `users.region_id / regions.name`
- 已实现 `src/schema_search.py`：字段级向量 + 分层关键词混合检索，复用知识库 ONNX 模型；`scripts/test_schema_search.py` 4 passed

## P4 展示与投递

- 录屏：CLI 一次完整 ReAct + Web 一次带工具时间线的对话
- README：补评测前后对比、RAG 架构、Docker、失败案例
- 博客/简历描述：突出手写 ReAct、SQL 安全、12 道盲测 12/12、RAG 迁移
- 投递

## 推荐执行顺序

1. P0 会话持久化（本轮开始）
2. P1 安全加固与测试
3. P2 Docker 部署
4. P3 schema 向量检索（可选）
5. P4 录屏/README/博客/投递

## Review 清单

- [x] 重启后会话上下文和 trace 能恢复
- [x] SQLite 文件不入 git
- [x] 不改变现有 API 的返回格式
- [x] 12 道盲测（`eval/blind_questions.json`）保持通过
- [x] README 写明持久化位置和清理方式

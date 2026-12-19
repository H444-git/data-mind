# FastAPI + SSE 实战任务清单

> 目标：把已经跑通的 CLI Agent 包成 Web 服务，做一个能在浏览器里对话、能看到工具调用过程的页面。
> 方式：你写，我 review。卡住超过 30 分钟就来问我，别硬扛。

## 最终效果

```
浏览器  web/index.html
   │  POST /api/chat/stream（fetch + ReadableStream）
   ▼
FastAPI  app/main.py
   │  sessions[session_id].chat(message, on_event=...)
   ▼
src/agent_rewrite.py（你重写的 ReAct 循环）
   │
   ▼
src/tools.py → src/db.py → SQLite
```

页面左边聊天，右边一个"思考过程"时间线：调用了什么工具、参数是什么、返回几行、耗时多少。

---

## 0. 环境准备（10 分钟）

在 `requirements.txt` 里加两行：

```txt
fastapi>=0.115.0
uvicorn[standard]>=0.34.0
```

安装：

```bash
cd E:/My_Project/agent/data-mind
.venv/Scripts/python.exe -m pip install -r requirements.txt
```

新建目录：

```
app/
├── __init__.py
├── main.py
├── schemas.py
web/
└── index.html
```

---

## 1. 概念速成（照着敲一遍，别背）

### 1.1 一个最小 FastAPI 服务

```python
# demo.py
from fastapi import FastAPI

app = FastAPI()

@app.get("/api/health")
def health():
    return {"status": "ok"}
```

运行：

```bash
uvicorn demo:app --reload --port 8000
```

浏览器访问 `http://127.0.0.1:8000/api/health`，看到 `{"status":"ok"}` 就对了。

**要点**：`@app.get` 是路由装饰器；函数返回值自动转 JSON；`--reload` 改代码自动重启。

### 1.2 Pydantic：定义请求体

```python
from pydantic import BaseModel, Field

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None
```

```python
@app.post("/api/chat")
def chat(req: ChatRequest):
    return {"echo": req.message}
```

**要点**：参数类型写成 `ChatRequest`，FastAPI 会自动解析 JSON、校验字段；校验失败自动返回 422。这就是"入参校验不用自己写"。

### 1.3 调用你已有的 Agent

```python
from src.agent_rewrite import AgentRewrite

agent = AgentRewrite()
answer = agent.chat("一共有多少用户")
print(answer)
print(agent.trace)        # 每步的工具调用记录
print(agent.total_tokens) # 本轮 token
```

`AgentRewrite.chat` 是**同步阻塞**的（内部调 LLM 要等几秒）。所以路由函数用 `def` 而不是 `async def`，FastAPI 会自动把它丢到线程池，不会卡死其他请求。

### 1.4 SSE：服务器往浏览器推事件

SSE 的格式很简单，一条事件长这样：

```
event: tool_start
data: {"name": "run_sql", "arguments": {"sql": "SELECT ..."}}

```

注意**最后要有两个换行** `\n\n`，这是事件分隔符。

最小例子：

```python
import json
import time
from fastapi.responses import StreamingResponse

def tick_stream():
    for i in range(3):
        yield f"event: tick\ndata: {json.dumps({'i': i})}\n\n"
        time.sleep(0.5)

@app.get("/demo/stream")
def demo_stream():
    return StreamingResponse(tick_stream(), media_type="text/event-stream")
```

测试：

```bash
curl -N http://127.0.0.1:8000/demo/stream
```

---

## 2. 任务列表（按天做）

### Day 1：跑通最小服务 + 健康检查

**文件**：`app/main.py`、`app/schemas.py`、`app/__init__.py`

**做**：

1. 创建 `app` 包，`main.py` 里创建 `app = FastAPI(title="DataMind API")`。
2. 实现 `GET /api/health`，返回 `{"status": "ok", "model": "deepseek-chat"}`。
3. `schemas.py` 里定义 `ChatRequest` 和 `ChatResponse`：

```python
class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None

class ChatResponse(BaseModel):
    session_id: str
    answer: str
    tokens: int
```

**验收**：

```bash
uvicorn app.main:app --reload --port 8000
curl -s http://127.0.0.1:8000/api/health
```

看到 JSON 即通过。

---

### Day 2：非流式对话接口 + 会话管理

**文件**：`app/main.py`

**做**：

1. 用字典保存会话：`sessions: dict[str, AgentRewrite] = {}`。
2. `POST /api/chat`：
   - 没有 `session_id` 就生成一个（`uuid.uuid4().hex`），并新建 `AgentRewrite`；
   - 有且存在就复用，保持多轮上下文；
   - 调用 `agent.chat(req.message)`；
   - 返回 `ChatResponse`，顺便把 `agent.trace` 也带上（方便调试）。

**提示**：你可以把"取或建会话"抽成一个函数：

```python
def get_session(session_id: str | None) -> tuple[str, AgentRewrite]:
    ...
```

**验收**：

```bash
curl -s -X POST http://127.0.0.1:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"一共有多少名用户？"}'
```

再发第二轮，把上一轮返回的 `session_id` 带上，问"那男性和女性各多少？"，能结合上下文回答即通过。

**这一天的学习重点**：路由、Pydantic 校验、依赖注入（可选）、会话状态。

---

### Day 3：SSE 流式接口（先做简单版）

**文件**：`app/main.py`

**做**：

1. 写一个 `sse(event: str, data: dict) -> str` 工具函数，返回 `f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"`。
2. `POST /api/chat/stream`：
   - 复用 Day 2 的会话逻辑；
   - 定义 `on_event(kind, name, payload)` 回调，把事件塞进列表；
   - 调 `agent.chat(req.message, on_event=on_event)`；
   - 用 `StreamingResponse` 依次 yield：
     - `session`：`{"session_id": sid}`
     - 每个 `tool_start` / `tool_end`
     - `answer`：`{"content": answer}`
     - `done`：`{"tokens": agent.total_tokens}`
3. 响应头加上 `Cache-Control: no-cache`、`X-Accel-Buffering: no`。

**简单版说明**：这个版本是等 `agent.chat` 全部跑完，再把事件一次性推出去。能跑通 SSE，但看不到"边调工具边推送"的效果。

**验收**：

```bash
curl -N -X POST http://127.0.0.1:8000/api/chat/stream \
  -H "Content-Type: application/json" \
  -d '{"message":"2026年各品类销售额排名"}'
```

能看到 `event: tool_start`、`event: answer`、`event: done` 依次输出即通过。

**进阶（今天做不出来就明天）**：用 `queue.Queue` + `threading.Thread` 把 `agent.chat` 放到子线程跑，主生成器从队列取事件，实现真正的实时推送。提示：`on_event` 里 `q.put(...)`，生成器里 `while (item := q.get()) is not None: yield ...`。

---

### Day 4：单页聊天界面

**文件**：`web/index.html`

**做**：

1. 一个聊天框 + 输入框 + 发送按钮，纯 HTML/CSS/JS，不引框架。
2. `POST /api/chat/stream` 用 `fetch`，不能用 `EventSource`（它不支持 POST 和自定义请求头）。
3. 用 `response.body.getReader()` + `TextDecoder` 逐块读取，按 `\n\n` 切分事件，解析 `event:` 和 `data:` 两行。
4. 把 `tool_start` / `tool_end` 渲染到右侧"思考过程"时间线。
5. `session_id` 存在 `localStorage`，刷新页面还能继续上一轮。
6. 页面里加一句提示："第一次调用可能需要 2~5 秒"。

**SSE 解析提示**（前端最容易错的地方）：

```js
let buffer = ''
const reader = res.body.getReader()
const decoder = new TextDecoder()
while (true) {
  const { value, done } = await reader.read()
  if (done) break
  buffer += decoder.decode(value, { stream: true })
  const parts = buffer.split('\n\n')
  buffer = parts.pop()              // 最后一段可能不完整，留到下次
  for (const part of parts) {
    const lines = part.split('\n')
    const event = lines.find(l => l.startsWith('event: '))?.slice(7)
    const data = lines.filter(l => l.startsWith('data: '))
                     .map(l => l.slice(6)).join('\n')
    if (event && data) handleEvent(event, JSON.parse(data))
  }
}
```

**验收**：浏览器打开 `http://127.0.0.1:8000/`（Day 5 配静态文件），提问"上个月各品类销售额"，左边出回答，右边出工具调用时间线。

---

### Day 5：收尾

**做**：

1. `main.py` 里挂静态目录：`app.mount("/", StaticFiles(directory="web", html=True), name="web")`，注意要放在所有 `/api` 路由**之后**。
2. 错误处理：
   - 空消息 → 400；
   - 未知 `session_id` → 新建会话而不是报错；
   - Agent 抛异常 → 返回 500，前端显示"服务开小差了"。
3. 加一个 `GET /api/trace/{session_id}`，返回该会话的 trace，方便调试和演示。
4. 更新 README：加"Web 运行方式"和一张截图。
5. 用 `curl` 把 3 个接口各测一遍，确认没有 500。

---

## 3. 测试命令汇总

```bash
# 启动
uvicorn app.main:app --reload --port 8000

# 健康检查
curl -s http://127.0.0.1:8000/api/health

# 非流式
curl -s -X POST http://127.0.0.1:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"一共有多少名用户？"}'

# 流式（-N 关闭缓冲）
curl -N -X POST http://127.0.0.1:8000/api/chat/stream \
  -H "Content-Type: application/json" \
  -d '{"message":"2026年各品类销售额排名"}'
```

---

## 4. 常见坑（先看，能省你两小时）

| 坑 | 现象 | 正确做法 |
|---|---|---|
| 在 `async def` 里直接调同步 `agent.chat` | 一个请求卡住，其他请求全排队 | 用 `def` 路由，或 `run_in_threadpool` |
| SSE 少写一个 `\n\n` | 浏览器收不到事件 | 每条事件以两个换行结尾 |
| 用 `EventSource` 发 POST | 405 或收不到 | 用 `fetch` + `ReadableStream` |
| 静态目录挂载顺序错 | `/api` 全 404 | `app.mount("/", ...)` 放在最后 |
| `json.dumps` 中文变 `\uXXXX` | 前端显示乱码 | `ensure_ascii=False` |
| 会话字典只增不减 | 内存慢慢涨 | MVP 可接受，README 里写明；后续加过期清理 |
| 浏览器跨域 | CORS 报错 | 同源部署（FastAPI 直接托管页面）就不需要 CORS |
| 端口被占 | `Address already in use` | 换 `--port 8001`，或查占用进程 |

---

## 5. 我 review 时会看什么

- [ ] `uvicorn app.main:app --reload` 能直接起来，无报错
- [ ] 三个接口都有 Pydantic 入参/返回模型
- [ ] `POST /api/chat` 第二轮能记住上下文
- [ ] SSE 格式正确，`curl -N` 能看到完整事件序列
- [ ] 前端能处理"半截事件"（buffer 逻辑）
- [ ] 空消息、LLM 异常有兜底，不会 500 裸奔
- [ ] API key 只在后端，前端和 GitHub 里都没有
- [ ] 代码有中文注释，变量名能看懂
- [ ] README 的启动步骤能让别人照着跑起来

---

## 6. 写完怎么交给我

直接跟我说"FastAPI 写完了"，我会读 `app/` 和 `web/` 下的代码，逐条对照上面的清单 review，给你修改意见。

如果卡住，把**报错原文 + 你写的相关代码**发我，别只发"报错了"。

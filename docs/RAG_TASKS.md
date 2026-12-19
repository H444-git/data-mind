# RAG 增强任务清单（复用旧项目 text2vec + FAISS）

> 注：当前实现已迁移到 `fastembed + BAAI/bge-small-zh-v1.5（ONNX）+ FAISS`，不需要 torch；下文 text2vec 是早期方案记录。

> 目标：把 `rag-agent-api` 的检索层抽出来，做成 DataMind 的一个工具，让 Agent 能查业务口径和 SQL 示例。
> 方式：你写，我 review。只复用检索，不要复制旧项目的 `rag_chat` 循环。

## 最终效果

```
用户："客单价最高的品类是哪个？"
        │
        ▼
Agent 不确定"客单价"口径
        │
        ▼
search_knowledge("客单价 定义")   ← 新工具
        │
        ▼
检索到 glossary.md 里的定义
        │
        ▼
生成 SQL → run_sql → 回答
```

架构仍然是一个 FastAPI 服务：

```
src/agent_rewrite.py
        │ 调用工具
        ▼
src/tools.py ──► src/knowledge.py ──► knowledge/*.md
                     │
                     ├── text2vec SentenceModel（懒加载）
                     └── FAISS IndexFlatIP
```

## 0. 依赖

已经准备好 `requirements-rag.txt`，内容是在原依赖上加：

```txt
text2vec
faiss-cpu
torch
transformers<5
datasets<5
langchain-text-splitters
numpy
```

安装（二选一）：

```bash
# 直接装
.venv/Scripts/python.exe -m pip install -r requirements-rag.txt
```

如果 torch 下载慢，先装 CPU 版：

```bash
.venv/Scripts/python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu
.venv/Scripts/python.exe -m pip install -r requirements-rag.txt
```

国内下载模型慢的话，在 `.env` 里加：

```txt
HF_ENDPOINT=https://hf-mirror.com
```

第一次检索会下载 `text2vec` 的模型，可能要几分钟；之后走缓存。

> 注意：torch 这套依赖 1~2GB，这是复用旧项目的代价。你确认好再装，别在演示前临时装。

## 1. 知识库文档（已经准备好）

```
knowledge/
├── schema.md      # 6 张表的结构、关系、查询约定
├── glossary.md    # 客单价、环比、退款率、上个月等口径
└── examples.md    # 8 条自然语言 → SQL 示例
```

你可以按自己的业务继续加，但不要把这些内容整段复制进系统提示词；RAG 的价值就是"按需检索"。

## 2. 新建 `src/knowledge.py`

对外只暴露两个东西：

```python
class KnowledgeBase:
    def search(self, query: str, top_k: int = 4, threshold: float = 0.35) -> list[dict]:
        """返回 [{"text": ..., "score": ..., "source": ...}, ...]"""


def get_knowledge_base() -> KnowledgeBase:
    """全局单例，第一次调用时初始化。"""
```

内部建议这样组织：

```python
class KnowledgeBase:
    def __init__(self, docs_dir: Path):
        self.docs_dir = docs_dir
        self.model = None          # 懒加载，别在模块顶层加载
        self.index = None
        self.chunks: list[dict] = []
        self._ready = False

    def _ensure_ready(self) -> None:
        if self._ready:
            return
        self._load_documents()     # 读 md、切块
        self._build_index()        # 编码、归一化、建 FAISS
        self._ready = True

    def _load_documents(self) -> None:
        # 遍历 knowledge/*.md
        # 按 ## 标题切 section，保留 source 和 heading
        ...

    def _build_index(self) -> None:
        # from text2vec import SentenceModel
        # self.model = SentenceModel()
        # vectors = self.model.encode([c["text"] for c in self.chunks])
        # np.array(...).astype("float32")
        # faiss.normalize_L2(vectors)
        # index = faiss.IndexFlatIP(dim); index.add(vectors)
        ...

    def search(self, query, top_k=4, threshold=0.35) -> list[dict]:
        # self._ensure_ready()
        # q = np.array([self.model.encode(query)]).astype("float32")
        # faiss.normalize_L2(q)
        # scores, indices = self.index.search(q, top_k)
        # 过滤 score < threshold，返回 text/score/source
        ...
```

几个关键要求：

1. **懒加载**：`import src.knowledge` 不能触发模型下载；第一次 `search()` 才初始化。
2. **必须归一化**：`faiss.normalize_L2` 之后，`IndexFlatIP` 的内积才等于余弦相似度。
3. **按标题切块**：`schema.md` / `glossary.md` 是结构化文档，按 `##` 切比固定字数切更准。每块控制在 300~500 字。
4. **返回 `source`**：至少保留文件名，最好带标题，trace 面板要展示"答案是从哪块知识来的"。
5. **空知识库要兜底**：没有文档时 `search()` 返回 `[]`，不要抛异常。

## 3. 在 `src/tools.py` 加工具

在 `TOOL_SCHEMAS` 里加：

```python
{
    "type": "function",
    "function": {
        "name": "search_knowledge",
        "description": (
            "检索业务口径、表结构说明和 SQL 示例。"
            "遇到不确定的业务术语（客单价、环比、退款率、GMV）"
            "或不确定表关系时，先调用它。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索关键词"}
            },
            "required": ["query"],
        },
    },
}
```

在 `execute_tool` 里加分支：

```python
if name == "search_knowledge":
    results = get_knowledge_base().search(arguments.get("query", ""))
    return {"query": arguments.get("query", ""), "results": results}
```

工具层已经有异常兜底，所以检索失败会返回 `{"error": ...}`，模型可以继续。

## 4. 在 `src/prompts.py` 加规则

在"工作流程"里加一条：

```text
遇到业务口径不明确（客单价、环比、退款率、GMV）或不确定表关系时，
先调用 search_knowledge 检索业务文档，再写 SQL。
简单计数、单表查询不要调用。
```

最后一句很重要：不写"简单查询不要调用"，模型可能每道题都去检索，浪费时间和 token。

## 5. 测试

### 5.1 直接测检索

```bash
.venv/Scripts/python.exe -c "
from src.knowledge import get_knowledge_base
kb = get_knowledge_base()
for r in kb.search('客单价 定义'):
    print(round(r['score'], 3), r['source'], r['text'][:80])
"
```

第一次会加载模型，慢是正常的。应该命中 `knowledge/glossary.md`，分数 > 0.35。

### 5.2 测 Agent

```bash
.venv/Scripts/python.exe -m src.main --ask "客单价最高的品类是哪个？"
```

trace 里应该出现：

```
调用工具 search_knowledge {...}
调用工具 run_sql {...}
```

如果只调 `run_sql` 就答了，说明提示词规则没生效，或者模型觉得不需要检索。

### 5.3 测"不该调用"的情况

```bash
.venv/Scripts/python.exe -m src.main --ask "一共有多少名用户？"
```

简单计数不应该调 `search_knowledge`。如果调了，说明提示词写得太宽，收紧一点。

### 5.4 评测

把 `eval/run_eval.py` 的 import 从 `src.agent.Agent` 换成你自己的：

```python
from src.agent_rewrite import AgentRewrite
```

然后加 5 道需要业务口径的题，例如：

- 客单价最高的品类是哪个？
- 2026 年的退款率是多少？
- 上个月销量最高的品类是哪个？
- GMV 是多少？
- 2026 年每月销售额趋势

对比"加 RAG 前 / 加 RAG 后"的准确率，这个数字就是简历上的亮点。

## 常见坑

| 坑 | 现象 | 正确做法 |
|---|---|---|
| 模块顶层加载模型 | import 或启动服务卡几十秒 | `search()` 第一次调用时再 `SentenceModel()` |
| 忘记归一化 | 检索分数不对、结果乱 | 文档和 query 都 `faiss.normalize_L2` |
| 切块太小 | 一块只有一句话，上下文不完整 | 300~500 字，按 `##` 切，保留标题 |
| 阈值太高 | 什么都检索不到 | 从 0.35 开始，看结果再调 |
| 知识库为空 | `shape[1]` 报错 | 空列表直接返回 `[]` |
| 每道题都检索 | 慢、费 token | 提示词限定"口径不明确时才调用" |
| 复制旧 `rag_chat` | 和 DataMind 的循环冲突 | 只复用检索函数，不要旧循环 |

## 我 review 时会看什么

- [ ] `import src.knowledge` 不会加载模型（启动快）
- [ ] `search()` 返回 `text / score / source`
- [ ] 空知识库、模型异常都有兜底
- [ ] `search_knowledge` 工具描述清楚，模型知道什么时候用
- [ ] 提示词没有让它对简单问题也检索
- [ ] CLI trace 能看到 `search_knowledge` → `run_sql`
- [ ] 评测脚本用的是 `AgentRewrite`
- [ ] README 补了 RAG 架构和评测对比

---

先做第 2 步 `src/knowledge.py`，写完跑 5.1 的检索测试，把输出贴我。检索通了再改工具和提示词。

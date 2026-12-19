from pathlib import Path
from typing import TYPE_CHECKING, Optional

import os
import re
import sys
import threading

if TYPE_CHECKING:
    import numpy as np

# 触发 .env 加载（HF_ENDPOINT 等），不加载模型
import src.config  # noqa: F401


class KnowledgeBase:
    """基于 FAISS 的本地 Markdown 知识库检索器。

    对外只暴露 search()；模型加载、切块、建索引都在首次检索时懒执行。
    """

    def __init__(self, docs_dir: Path):
        self.docs_dir = Path(docs_dir)
        self.model = None
        self.index = None
        self.chunks: list[dict] = []
        self._ready = False
        self._lock = threading.Lock()
        self._model_lock = threading.Lock()
        self.chunk_size = 400
        self.chunk_overlap = 60
        self.max_code_section_chars = 800
        self.min_intro_body_chars = 80

    def _ensure_model(self):
        """懒加载 fastembed 模型（与 _lock 解耦，供知识库与 Schema 检索共享）。"""
        if self.model is not None:
            return self.model
        with self._model_lock:
            if self.model is not None:
                return self.model
            from fastembed import TextEmbedding

            cache_dir = os.getenv("FASTEMBED_CACHE_PATH") or str(
                Path(__file__).resolve().parent.parent / "models" / "fastembed"
            )
            self.model = TextEmbedding(
                model_name="BAAI/bge-small-zh-v1.5",
                cache_dir=cache_dir,
            )
            return self.model

    def encode_texts(self, texts: list[str]) -> Optional["np.ndarray"]:
        """批量编码并返回 L2 归一化 float32 向量；失败时返回 None 供上层 fallback。"""
        if not texts:
            return None
        try:
            import numpy as np

            model = self._ensure_model()
            vecs = np.asarray(list(model.embed(texts)), dtype=np.float32)
            norms = np.linalg.norm(vecs, axis=1, keepdims=True)
            norms = np.where(norms == 0.0, 1.0, norms)
            return vecs / norms
        except Exception as exc:  # noqa: BLE001
            print(f"向量编码失败，将降级为关键词匹配：{exc}", file=sys.stderr)
            return None

    def _ensure_ready(self) -> None:
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            try:
                self._load_documents()
                self._build_index()
            except Exception as exc:  # noqa: BLE001 - 失败时不锁死 _ready，保留重试机会
                print(f"知识库初始化失败：{exc}", file=sys.stderr)
                self.index = None
                return
            self._ready = True

    def _load_documents(self) -> None:
        """遍历 knowledge/*.md，按 Markdown 标题切 section，再按字数切 chunk。

        每块保留 source（文件名）和 heading（标题路径），供 trace 面板展示来源。
        """
        self.chunks = []
        if not self.docs_dir.exists() or not self.docs_dir.is_dir():
            print(f"知识库目录 {self.docs_dir} 不存在", file=sys.stderr)
            return

        md_files = sorted(self.docs_dir.glob("*.md"))
        if not md_files:
            print(f"知识库目录 {self.docs_dir} 下没有 .md 文件", file=sys.stderr)
            return

        from langchain_text_splitters import (
            MarkdownHeaderTextSplitter,
            RecursiveCharacterTextSplitter,
        )

        # 先按 #/##/### 切 section，保留标题层级
        md_splitter = MarkdownHeaderTextSplitter(
            headers_to_split_on=[("#", "h1"), ("##", "h2"), ("###", "h3")],
            strip_headers=False,
        )
        # 再对每个 section 按字数切块，中文标点作为优先分隔符
        char_splitter = RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
            separators=["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""],
        )

        for path in md_files:
            try:
                text = path.read_text(encoding="utf-8")
            except OSError as e:
                # 单个文件读失败不中断整体加载
                print(f"读取 {path} 失败：{e}", file=sys.stderr)
                continue

            docs = md_splitter.split_text(text)
            has_subsections = any(
                "h2" in d.metadata or "h3" in d.metadata for d in docs
            )
            for doc in docs:
                content = doc.page_content.strip()
                if not content:
                    continue
                body_only = re.sub(r"(?m)^#{1,6}\s+.*$", "", content).strip()
                if not body_only:
                    continue
                # 跳过文件开头仅有 # 一级标题的简短说明块
                if (
                    has_subsections
                    and "h2" not in doc.metadata
                    and "h3" not in doc.metadata
                    and len(body_only) < self.min_intro_body_chars
                ):
                    continue

                heading = " > ".join(v for _, v in doc.metadata.items() if v)
                if "```" in content and len(content) <= self.max_code_section_chars:
                    sub_chunks = [content]
                else:
                    sub_chunks = char_splitter.split_text(content)

                for chunk in sub_chunks:
                    chunk = chunk.strip()
                    if not chunk:
                        continue
                    self.chunks.append(
                        {
                            "text": chunk,
                            "source": path.name,
                            "heading": heading,
                            "score": 0.0,
                        }
                    )

    def _build_index(self) -> None:
        """编码所有 chunk 并建 FAISS 内积索引。

        IndexFlatIP + L2 归一化 => 内积等于余弦相似度，越大越相似。
        """
        if not self.chunks:
            # 空知识库不建索引，search 会直接返回 []
            self.index = None
            return

        import faiss
        import numpy as np

        # 复用 _ensure_model（共享模型锁与 FASTEMBED_CACHE_PATH），避免重复加载
        model = self._ensure_model()
        vectors = list(model.embed([c["text"] for c in self.chunks]))
        vecs_faiss = np.asarray(vectors, dtype="float32")  # FAISS 要求 float32
        dim = vecs_faiss.shape[1]

        self.index = faiss.IndexFlatIP(dim)
        faiss.normalize_L2(vecs_faiss)  # 归一化后内积 = 余弦相似度
        self.index.add(vecs_faiss)

    def search(self, query: str, top_k: int = 4, threshold: float = 0.35) -> list[dict]:
        """检索最相关的 top_k 个知识块。

        返回 [{"text", "score", "source", "heading"}, ...]；
        知识库为空或没有满足阈值的块时返回 []，不抛异常。
        """
        self._ensure_ready()

        # 空库兜底：没有 chunk 或索引未建立时直接返回空
        if not self.chunks or self.index is None or self.model is None:
            return []

        try:
            import faiss
            import numpy as np

            query_vec = next(self.model.query_embed(query))
            query_vec_faiss = np.array([query_vec]).astype("float32")
            faiss.normalize_L2(query_vec_faiss)  # 与建索引时保持一致

            # distances 是余弦相似度（因向量已归一化），indices 是 chunks 下标
            distances, indices = self.index.search(query_vec_faiss, top_k)
        except Exception as exc:  # noqa: BLE001 - 检索失败时返回空，不影响 Agent 主流程
            print(f"知识库检索失败：{exc}", file=sys.stderr)
            return []

        matched = []
        for dist, idx in zip(distances[0], indices[0]):
            if idx == -1:
                continue  # FAISS 结果不足 top_k 时的占位
            sim = float(dist)
            if sim < threshold:
                continue  # 低于阈值的不返回
            chunk = self.chunks[idx]
            matched.append(
                {
                    "text": chunk["text"],
                    "score": round(sim, 4),  # 保留 float，方便排序/比较
                    "source": chunk["source"],
                    "heading": chunk["heading"],
                }
            )

        return matched[:top_k]


# 模块级单例：首次 get_knowledge_base() 才创建，避免 import 副作用
_instance: Optional[KnowledgeBase] = None
_instance_lock = threading.Lock()
_DEFAULT_DOCS_DIR = Path(__file__).resolve().parent.parent / "knowledge"


def get_knowledge_base() -> KnowledgeBase:
    """全局单例，第一次调用时初始化。"""
    global _instance
    if _instance is None:
        with _instance_lock:
            if _instance is None:
                _instance = KnowledgeBase(_DEFAULT_DOCS_DIR)
    return _instance

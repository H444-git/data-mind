import re
import threading
from typing import Callable, Optional

_FK_RE = re.compile(r"关联\s*([a-zA-Z_][a-zA-Z0-9_]*)(?:\.[a-zA-Z_][a-zA-Z0-9_]*)?")
_COL_RE = re.compile(r"^([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:[\(（](.*)[\)）])?$", re.DOTALL)
_FIELD_SECTION_RE = re.compile(r"字段\s*[：:]")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_EMBED_EXAMPLE_RE = re.compile(r"[,，]\s*如(?=['\"‘“\s]|$)")
_EMBED_PUNCT_RE = re.compile(r"[\"'`‘’“”()（）,，、:：/｜|]+")


def _clean_embed_comment(comment: str, fk_note: str) -> str:
    """去除模板噪声与已回填的英文外键串，只保留语义词供向量编码（不影响 keyword 检索）。"""
    text = (comment or "").strip()
    if text == "主键":
        return ""
    if fk_note:
        text = _FK_RE.sub(" ", text)
    text = _EMBED_EXAMPLE_RE.sub(" ", text)
    text = _EMBED_PUNCT_RE.sub(" ", text)
    return " ".join(text.split())


# 按长度降序去除无区分度的查询填充词
_STOP_PHRASES = (
    "相关字段",
    "有哪些",
    "是什么",
    "有没有",
    "相关",
    "字段",
    "信息",
    "数据",
    "哪些",
    "什么",
    "怎么",
    "如何",
    "列表",
    "名称",
    "一下",
    "帮我",
    "查询",
    "查找",
    "统计",
    "的",
    "和",
    "与",
    "及",
    "或",
    "里",
    "中",
    "有",
)


def split_column_items(columns_text: str) -> list[str]:
    """按顶层逗号切分字段定义，避免拆散如 (地区名，如'华东','西北') 内部的逗号。"""
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in columns_text:
        if ch in ("(", "（"):
            depth += 1
        elif ch in (")", "）") and depth > 0:
            depth -= 1
        if ch in (",", "，") and depth == 0:
            part = "".join(buf).strip()
            if part:
                items.append(part)
            buf = []
            continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def parse_table_description(table: str, description: str) -> dict:
    """从 '表说明。字段：col1 (注释1), col2 (注释2)' 中提取表摘要与字段列表。"""
    desc = (description or "").strip()
    parts = _FIELD_SECTION_RE.split(desc, maxsplit=1)
    if len(parts) == 2:
        table_summary = parts[0].strip().rstrip("。；; ")
        raw_cols = split_column_items(parts[1].strip().rstrip("。"))
    else:
        table_summary = desc.rstrip("。；; ")
        raw_cols = []

    columns: list[dict] = []
    for raw in raw_cols:
        match = _COL_RE.match(raw)
        if not match:
            continue
        col_name = match.group(1)
        comment = (match.group(2) or "").strip()
        fk_tables = [t.lower() for t in _FK_RE.findall(comment)]
        columns.append(
            {
                "column": col_name,
                "comment": comment,
                "fk_tables": fk_tables,
            }
        )
    return {
        "table": table,
        "description": desc,
        "table_summary": table_summary or table,
        "columns": columns,
    }


def build_field_docs(
    table_descriptions: dict[str, str],
) -> tuple[list[dict], dict[str, str]]:
    """构建字段级检索文档，并将外键目标表摘要回填到引用字段上。"""
    parsed_tables = [
        parse_table_description(table, desc)
        for table, desc in table_descriptions.items()
    ]
    summary_map = {t["table"].lower(): t["table_summary"] for t in parsed_tables}
    desc_map = {t["table"]: t["description"] for t in parsed_tables}

    field_docs: list[dict] = []
    for tbl in parsed_tables:
        table = tbl["table"]
        table_summary = tbl["table_summary"]
        table_text = f"{table} {table_summary}".lower()

        if not tbl["columns"]:
            field_docs.append(
                {
                    "field": table,
                    "table": table,
                    "column": "",
                    "comment": "",
                    "direct_text": "",
                    "fk_text": "",
                    "table_text": table_text,
                    "embed_text": f"{table_summary} {table}",
                }
            )
            continue

        for col in tbl["columns"]:
            col_name = col["column"]
            comment = col["comment"]
            fk_summaries = [
                f"关联表{summary_map[ref]}"
                for ref in col["fk_tables"]
                if ref in summary_map
            ]
            fk_note = "、".join(dict.fromkeys(fk_summaries))
            direct_text = f"{col_name} {comment}".lower()
            fk_text = fk_note.lower()
            embed_comment = _clean_embed_comment(comment, fk_note)
            embed_text = " ".join(
                part
                for part in (table_summary, table, col_name, embed_comment, fk_note)
                if part
            )
            field_docs.append(
                {
                    "field": f"{table}.{col_name}",
                    "table": table,
                    "column": col_name,
                    "comment": comment,
                    "direct_text": direct_text,
                    "fk_text": fk_text,
                    "table_text": table_text,
                    "embed_text": embed_text,
                }
            )
    return field_docs, desc_map


def tokenize_query(query: str) -> list[str]:
    """提取英文标识符（含 table.col 与拆分名）和中文 bigram。"""
    raw = (query or "").strip()
    if not raw:
        return []

    tokens: list[str] = []
    for ident in _IDENT_RE.findall(raw):
        low = ident.lower()
        tokens.append(low)
        if "." in low:
            tokens.extend(part for part in low.split(".") if part)

    cleaned = raw
    for phrase in _STOP_PHRASES:
        cleaned = cleaned.replace(phrase, " ")

    cjk_chunks = _CJK_RE.findall(cleaned)
    if not cjk_chunks:
        cjk_chunks = _CJK_RE.findall(raw)

    for chunk in cjk_chunks:
        if len(chunk) == 1:
            tokens.append(chunk)
        elif len(chunk) == 2:
            tokens.append(chunk)
        else:
            tokens.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))

    return list(dict.fromkeys(tokens))


def keyword_score_doc(doc: dict, tokens: list[str]) -> float:
    """分层关键词权重：精确字段名 > 直接字段注释 > 外键目标表摘要 > 所属表摘要。"""
    if not tokens:
        return 0.0
    field_low = doc["field"].lower()
    col_low = doc["column"].lower()
    table_low = doc["table"].lower()
    direct_text = doc["direct_text"]
    fk_text = doc["fk_text"]
    table_text = doc["table_text"]

    score = 0.0
    for tok in tokens:
        if tok == field_low:
            score += 3.0
        elif col_low and tok == col_low:
            score += 2.5
        elif tok == table_low:
            score += 1.2
        elif tok in direct_text:
            score += 1.8
        elif tok in fk_text:
            score += 1.3
        elif tok in table_text:
            score += 0.8
    return score


def _default_embed_fn(texts: list[str]):
    from src.knowledge import get_knowledge_base

    return get_knowledge_base().encode_texts(texts)


class SchemaRetriever:
    """表/字段级 Schema 检索器：fastembed 向量检索 + 分层关键词融合，失败自动 fallback。"""

    def __init__(
        self,
        table_descriptions: dict[str, str],
        embed_fn: Optional[Callable[[list[str]], object]] = None,
        vec_weight: float = 0.65,
    ):
        self.field_docs, self.desc_map = build_field_docs(table_descriptions)
        self._embed_fn = embed_fn if embed_fn is not None else _default_embed_fn
        self._vec_weight = vec_weight
        self._matrix = None
        self._lock = threading.Lock()

    def _ensure_vectors(self):
        if self._matrix is not None:
            return self._matrix
        with self._lock:
            if self._matrix is not None:
                return self._matrix
            texts = [d["embed_text"] for d in self.field_docs]
            if not texts:
                return None
            matrix = self._embed_fn(texts)
            if matrix is not None:
                self._matrix = matrix
            return self._matrix

    def search(self, query: str, top_k: int = 4, max_fields: int = 8) -> dict:
        query = (query or "").strip()
        if not query or not self.field_docs:
            return {
                "query": query,
                "mode": "keyword_fallback",
                "matched_fields": [],
                "results": [],
            }

        tokens = tokenize_query(query)
        kw_scores = [keyword_score_doc(doc, tokens) for doc in self.field_docs]
        max_kw = max(kw_scores, default=0.0)

        matrix = self._ensure_vectors()
        q_vecs = self._embed_fn([query]) if matrix is not None else None

        if matrix is not None and q_vecs is not None and len(q_vecs) == 1:
            vec_scores = [float(x) for x in (matrix @ q_vecs[0])]
            if max_kw > 0.0:
                mode = "hybrid"
                kw_weight = 1.0 - self._vec_weight
                final_scores = [
                    self._vec_weight * v + kw_weight * (k / max_kw)
                    for v, k in zip(vec_scores, kw_scores)
                ]
                col_keep_ratio = 0.78
            else:
                mode = "vector_only"
                final_scores = vec_scores
                col_keep_ratio = 0.85
            ranked = sorted(
                zip(self.field_docs, final_scores),
                key=lambda item: (-item[1], item[0]["field"]),
            )
        else:
            mode = "keyword_fallback"
            ranked = sorted(
                ((doc, k) for doc, k in zip(self.field_docs, kw_scores) if k > 0.0),
                key=lambda item: (-item[1], item[0]["field"]),
            )
            col_keep_ratio = 0.55

        matched_fields = [
            {
                "field": doc["field"],
                "table": doc["table"],
                "column": doc["column"],
                "comment": doc["comment"],
                "score": round(score, 4),
            }
            for doc, score in ranked[:max_fields]
        ]

        # 按表聚合，并仅保留该表内高相关字段（避免把整表无关列全塞回去）
        grouped: dict[str, list[tuple[str, float]]] = {}
        table_best: dict[str, float] = {}
        for doc, score in ranked:
            table = doc["table"]
            if table not in table_best:
                table_best[table] = score
                grouped[table] = []
            if doc["column"]:
                grouped[table].append((doc["column"], score))

        top_tables = sorted(
            table_best.items(),
            key=lambda item: (-item[1], item[0]),
        )[:top_k]

        results: list[dict] = []
        for table, best_score in top_tables:
            threshold = best_score * col_keep_ratio
            cols = [col for col, sc in grouped[table] if sc >= threshold]
            results.append(
                {
                    "table": table,
                    "description": self.desc_map[table],
                    "matched_columns": cols,
                    "score": round(best_score, 4),
                }
            )

        return {
            "query": query,
            "mode": mode,
            "matched_fields": matched_fields,
            "results": results,
        }


_retriever_instances: dict[tuple[tuple[str, str], ...], SchemaRetriever] = {}
_retriever_lock = threading.Lock()


def get_schema_retriever(table_descriptions: dict[str, str]) -> SchemaRetriever:
    """按表描述内容缓存检索器，避免重复构建字段向量矩阵。"""
    key = tuple(sorted(table_descriptions.items()))
    retriever = _retriever_instances.get(key)
    if retriever is None:
        with _retriever_lock:
            retriever = _retriever_instances.get(key)
            if retriever is None:
                retriever = SchemaRetriever(table_descriptions)
                _retriever_instances[key] = retriever
    return retriever

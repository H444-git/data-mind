import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.schema_search import SchemaRetriever  # noqa: E402

SAMPLE_SCHEMA = {
    "users": "用户表。字段：id (主键), name (姓名), gender (性别), age (年龄), region_id (关联regions.id), registered_at (注册时间)",
    "regions": "地区表。字段：id (主键), name (地区名，如'华东','西北')",
    "orders": "订单主表。字段：id (主键), user_id (关联users.id), order_date (订单时间), status (状态: paid已支付/refunded已退款/cancelled已取消)",
    "order_items": "订单明细表。字段：id (主键), order_id (关联orders.id), product_id (关联products.id), quantity (数量), unit_price (成交单价)",
    "products": "商品表。字段：id (主键), name (商品名), category_id (关联categories.id), price (售价), cost (成本)",
    "categories": "品类表。字段：id (主键), name (品类名)",
}


def test_keyword_fallback_finds_user_region_fields():
    retriever = SchemaRetriever(SAMPLE_SCHEMA, embed_fn=lambda _: None)
    out = retriever.search("用户地区相关字段")
    assert out["mode"] == "keyword_fallback"

    top_fields = [item["field"] for item in out["matched_fields"][:3]]
    assert "users.region_id" in top_fields
    assert "regions.name" in top_fields

    by_table = {r["table"]: r["matched_columns"] for r in out["results"]}
    assert by_table["users"] == ["region_id"]
    assert by_table["regions"] == ["name"]


def test_hybrid_vector_finds_user_region_fields():
    retriever = SchemaRetriever(SAMPLE_SCHEMA)
    out = retriever.search("用户地区相关字段")
    assert out["mode"] == "hybrid"

    top_fields = [item["field"] for item in out["matched_fields"][:3]]
    assert "users.region_id" in top_fields
    assert "regions.name" in top_fields

    by_table = {r["table"]: r["matched_columns"] for r in out["results"]}
    assert "region_id" in by_table["users"]
    assert "name" in by_table["regions"]


def test_exact_english_column_ranks_first():
    retriever = SchemaRetriever(SAMPLE_SCHEMA)
    out = retriever.search("unit_price")
    assert out["matched_fields"][0]["field"] == "order_items.unit_price"


def test_fallback_no_match_returns_empty():
    retriever = SchemaRetriever(SAMPLE_SCHEMA, embed_fn=lambda _: None)
    out = retriever.search("zzzyyyxxx")
    assert out["mode"] == "keyword_fallback"
    assert out["results"] == []
    assert out["matched_fields"] == []

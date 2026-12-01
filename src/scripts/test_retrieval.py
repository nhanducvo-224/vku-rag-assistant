"""Script CLI kiểm thử chất lượng truy xuất (retrieval) trên ChromaDB.

Chạy được theo cả 2 cách:
    python src/scripts/test_retrieval.py
    python -m src.scripts.test_retrieval

Mặc định chạy 5 câu hỏi kiểm thử thực tế phủ đủ 4 tài liệu mẫu (CTĐT AI 2024,
CTĐT CNTT 2024, Quy định tổ chức thi 2022, Quy định CĐR Ngoại ngữ - Tin học 2018).
Có thể truyền thêm ``--query "..."`` để thử câu hỏi tùy ý.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Đảm bảo chạy được trực tiếp bằng `python src/scripts/test_retrieval.py`
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import config  # noqa: E402
from src.ingestion.embedder import GeminiEmbedder  # noqa: E402
from src.ingestion.vector_store import ChromaVectorStore  # noqa: E402

DEFAULT_TEST_QUERIES: list[tuple[str, str]] = [
    (
        "Điều kiện tốt nghiệp ngành Trí tuệ nhân tạo",
        "Điều kiện tốt nghiệp ngành Trí tuệ nhân tạo tại VKU gồm những yêu cầu gì?",
    ),
    (
        "Tra cứu chi tiết môn chuyên ngành trong bảng học phần CNTT",
        "Môn Đảm bảo chất lượng và Kiểm thử phần mềm thuộc chuyên ngành nào, mấy tín chỉ, học kỳ mấy và cần học trước môn gì?",
    ),
    (
        "Quy định sinh viên đi thi trễ",
        "Sinh viên đi thi kết thúc học phần trễ bao nhiêu phút thì không được dự thi?",
    ),
    (
        "Điều kiện điều chỉnh điểm sau khi chấm phúc khảo",
        "Khi chấm phúc khảo bài thi, điểm chênh lệch bao nhiêu thì được điều chỉnh và công nhận điểm mới?",
    ),
    (
        "Chuẩn đầu ra ngoại ngữ (đối chiếu văn bản cũ 2018 & CTĐT 2024)",
        "Chuẩn đầu ra ngoại ngữ để tốt nghiệp đại học tại VKU được quy định như thế nào?",
    ),
]


def _configure_stdio() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Kiểm thử truy xuất vector trên ChromaDB.")
    parser.add_argument("--top-k", type=int, default=3, help="Số lượng kết quả trả về cho mỗi câu hỏi.")
    parser.add_argument("--query", type=str, default="", help="Chạy riêng 1 câu hỏi tùy ý thay cho bộ 5 câu mặc định.")
    parser.add_argument("--doc-type", type=str, default="", help="Lọc theo doc_type (ctdt / quy_che / thong_bao).")
    return parser.parse_args()


def _preview(text: str, max_chars: int = 320) -> str:
    compact = " ".join(line.strip() for line in text.splitlines() if line.strip())
    return compact if len(compact) <= max_chars else compact[:max_chars] + "..."


def main() -> None:
    _configure_stdio()
    args = parse_args()

    store = ChromaVectorStore()
    total = store.count()
    if total == 0:
        print("ChromaDB đang rỗng! Hãy chạy `python src/scripts/ingest.py --reset` trước.")
        sys.exit(1)

    embedder = GeminiEmbedder()
    filters = {"doc_type": args.doc_type} if args.doc_type else None
    queries = [("Câu hỏi tùy chỉnh", args.query)] if args.query else DEFAULT_TEST_QUERIES

    print("=" * 80)
    print(f"VKU RAG RETRIEVAL TEST | Collection: {config.COLLECTION_NAME} ({total} chunks) | Top-{args.top_k}")
    print("=" * 80)

    for idx, (label, query) in enumerate(queries, start=1):
        print(f"\n[{idx}] {label}")
        print(f"    Query: {query}")
        q_vec = embedder.embed_query(query)
        results = store.search(q_vec, top_k=args.top_k, filters=filters)

        for rank, r in enumerate(results, start=1):
            m = r.metadata
            loc = m.get("article") or m.get("knowledge_block") or m.get("section") or ""
            page_info = ""
            if m.get("page_start"):
                ps, pe = m.get("page_start"), m.get("page_end")
                page_info = f" | Trang {ps}" if ps == pe else f" | Trang {ps}-{pe}"
            print(
                f"    Top {rank} | score={r.score:.4f} | {m.get('source_file')} "
                f"(type={m.get('doc_type')}, year={m.get('year')}){page_info}"
            )
            if loc:
                print(f"           Ngữ cảnh: {loc}")
            print(f"           Trích   : {_preview(r.text)}")

    print("\n" + "=" * 80)


if __name__ == "__main__":
    main()

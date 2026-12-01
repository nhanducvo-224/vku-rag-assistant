"""Script CLI nạp dữ liệu từ ``data/processed/`` vào ChromaDB.

Chạy được theo cả 2 cách:
    python src/scripts/ingest.py --reset
    python -m src.scripts.ingest --reset

Mặc định (không truyền ``--reset``) chạy ở chế độ nạp tăng tiến (incremental):
chỉ embed các file mới, file đổi nội dung hoặc file có metadata chỉnh tay mới.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

# Đảm bảo chạy được trực tiếp bằng `python src/scripts/ingest.py`
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import config  # noqa: E402
from src.ingestion.pipeline import IngestionPipeline  # noqa: E402


def _configure_stdio() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Nạp dữ liệu Markdown đã xử lý vào ChromaDB (VKU RAG Assistant)."
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Xóa toàn bộ collection hiện có và nạp lại toàn bộ tài liệu từ đầu.",
    )
    return parser.parse_args()


def main() -> None:
    _configure_stdio()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )
    # Giảm log ồn từ các thư viện bên thứ ba
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("chromadb").setLevel(logging.WARNING)

    args = parse_args()
    print("=" * 72)
    print("VKU RAG ASSISTANT - DATA INGESTION")
    print(f"  Nguồn dữ liệu : {config.PROCESSED_DIR}")
    print(f"  Vector store  : {config.CHROMA_DIR} (collection: {config.COLLECTION_NAME})")
    print(f"  Embedding     : {config.EMBEDDING_MODEL}")
    print(f"  Chế độ        : {'RESET (nạp lại toàn bộ)' if args.reset else 'INCREMENTAL (tăng tiến)'}")
    print("=" * 72)

    pipeline = IngestionPipeline()
    report = pipeline.run(reset=args.reset)

    print("\n" + "-" * 72)
    print("KẾT QUẢ NẠP DỮ LIỆU:")
    for item in report.files:
        manual_note = f" | thủ công: {', '.join(item.manual_fields)}" if item.manual_fields else ""
        chunker_note = f" | {item.chunker_name}" if item.chunker_name else ""
        course_note = f" | {item.course_count} học phần" if item.course_count else ""
        print(
            f"  [{item.status.upper():8s}] {item.source_file} "
            f"({item.doc_type or '-'}) -> {item.chunk_count} chunks{course_note}{chunker_note}{manual_note}"
        )
    print("-" * 72)
    print(f"Tổng số chunk hiện lưu trong ChromaDB : {report.total_chunks_in_store}")
    print(f"Tổng số học phần lưu trong courses.db : {report.total_courses_in_store}")
    print(f"Danh mục metadata đã cập nhật tại     : {config.METADATA_CATALOG_PATH}")
    print("=" * 72)


if __name__ == "__main__":
    main()

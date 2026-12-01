"""CLI đồng bộ dữ liệu toàn trường từ ``daotao.vku.udn.vn`` (Crawl -> Parse -> Ingest).

Ví dụ sử dụng:
    .\\venv\\Scripts\\python.exe -m src.scripts.sync_vku_data --dry-run
    .\\venv\\Scripts\\python.exe -m src.scripts.sync_vku_data --crawl --parse --max-ocr-files 2 --ingest
    .\\venv\\Scripts\\python.exe -m src.scripts.sync_vku_data --parse --max-ocr-files 5 --ingest
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import config  # noqa: E402
from src.crawler.vku_crawler import VKUCrawler  # noqa: E402
from src.ingestion.parsers import DocumentParserDispatcher  # noqa: E402
from src.ingestion.pipeline import IngestionPipeline  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Đồng bộ dữ liệu CTĐT & Quy chế từ daotao.vku.udn.vn (an toàn, không đụng data/app.db)."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Chỉ quét trang VKU và lưu data/crawl_manifest.json, không tải file.",
    )
    parser.add_argument(
        "--crawl",
        action="store_true",
        help="Quét trang VKU và tải toàn bộ file còn thiếu về data/raw/.",
    )
    parser.add_argument(
        "--parse",
        action="store_true",
        help="Parse 100%% file .docx & PDF Text; giới hạn số file PDF Scan OCR theo --max-ocr-files.",
    )
    parser.add_argument(
        "--max-ocr-files",
        type=int,
        default=2,
        help="Số file PDF Scan tối đa được chạy OCR trong lượt này (-1 = không giới hạn, mặc định: 2).",
    )
    parser.add_argument(
        "--ingest",
        action="store_true",
        help="Chạy nạp tăng tiến (incremental) vào data/chroma_db và data/courses.db.",
    )
    parser.add_argument(
        "--max-ingest-files",
        type=int,
        default=-1,
        help="Giới hạn số file mới nạp vào ChromaDB mỗi lượt (-1 = không giới hạn).",
    )
    parser.add_argument("--only-ctdt", action="store_true", help="Chỉ quét/tải mục CTĐT.")
    parser.add_argument("--only-quy-che", action="store_true", help="Chỉ quét/tải mục Quy chế - Quy định.")
    return parser.parse_args()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("chromadb").setLevel(logging.WARNING)

    args = parse_args()
    if not any([args.dry_run, args.crawl, args.parse, args.ingest]):
        print("Vui lòng chọn ít nhất một cờ: --dry-run, --crawl, --parse, --ingest (dùng -h để xem chi tiết).")
        return

    include_ctdt = not args.only_quy_che
    include_quy_che = not args.only_ctdt

    # 1. CRAWL / DRY-RUN
    if args.dry_run or args.crawl:
        crawler = VKUCrawler()
        docs = crawler.discover_all(include_ctdt=include_ctdt, include_quy_che=include_quy_che)
        if args.crawl:
            docs = crawler.download_all(docs)
        else:
            crawler.save_manifest(docs)

        print("\n" + "=" * 78)
        print("TỔNG KẾT KHẢO SÁT / TẢI TÀI LIỆU TỪ daotao.vku.udn.vn:")
        print(f"  Tổng tài liệu phát hiện : {len(docs)}")
        print(f"  Theo loại               : {dict(Counter(d.doc_type for d in docs))}")
        print(f"  Theo định dạng          : {dict(Counter(d.file_ext for d in docs))}")
        print(f"  Theo trạng thái         : {dict(Counter(d.status for d in docs))}")
        majors_found = sorted({d.major for d in docs if d.doc_type == "ctdt" and d.major and d.major != "Chung"})
        print(f"  Các ngành CTĐT ({len(majors_found)})     : {', '.join(majors_found)}")
        print(f"  Manifest đã lưu tại     : {config.CRAWL_MANIFEST_PATH}")
        print("=" * 78)

    # 2. PARSE (DOCX + Smart PDF)
    if args.parse:
        dispatcher = DocumentParserDispatcher()
        p_report = dispatcher.parse_all(max_ocr_files=args.max_ocr_files)

        print("\n" + "=" * 78)
        print("TỔNG KẾT PARSE TÀI LIỆU (data/raw -> data/processed):")
        print(f"  Theo loại       : {dict(Counter(r.kind for r in p_report.results))}")
        print(f"  Theo trạng thái : {dict(Counter(r.status for r in p_report.results))}")

        pending = p_report.pending_ocr_files()
        if pending:
            print(f"\n  [CHỜ OCR TIẾP] Còn {len(pending)} file PDF Scan chưa chạy OCR:")
            for item in pending:
                print(f"    - {item.raw_path} ({item.pages} trang, cần OCR {item.ocr_pages} trang)")
            print(
                "\n  -> Lệnh chạy tiếp OCR phần còn lại:\n"
                "     .\\venv\\Scripts\\python.exe -m src.scripts.sync_vku_data --parse --max-ocr-files 3 --ingest"
            )
        print("=" * 78)

    # 3. INGEST (Incremental — KHÔNG chạm data/app.db)
    if args.ingest:
        pipeline = IngestionPipeline()
        max_f = args.max_ingest_files if args.max_ingest_files > 0 else None
        i_report = pipeline.run(reset=False, max_files=max_f)

        print("\n" + "=" * 78)
        print("TỔNG KẾT NẠP TĂNG TIẾN (ChromaDB + courses.db):")
        status_cnt = Counter(f.status for f in i_report.files)
        print(f"  Trạng thái file              : {dict(status_cnt)}")
        print(f"  Tổng chunks trong ChromaDB   : {i_report.total_chunks_in_store}")
        print(f"  Tổng học phần trong courses  : {i_report.total_courses_in_store}")
        print(f"  Danh mục metadata            : {config.METADATA_CATALOG_PATH}")
        print("=" * 78)


if __name__ == "__main__":
    main()

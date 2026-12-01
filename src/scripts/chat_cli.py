"""Giao diện chat tương tác trên Windows PowerShell cho VKU RAG Assistant.

Cách chạy:
    .\\venv\\Scripts\\python.exe -m src.scripts.chat_cli
"""

from __future__ import annotations

import logging
import sys

from src.rag import VKURAGEngine

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")


HELP_TEXT = """
Các lệnh hỗ trợ:
  /help                      Xem hướng dẫn sử dụng
  /list                      Xem danh sách tài liệu đang có trong hệ thống
  /summary <ngành/tên file>  Tóm tắt toàn văn tài liệu (vd: /summary trí tuệ nhân tạo)
  /audience 12|sv            Đổi đối tượng tư vấn (12 = học sinh lớp 12, sv = sinh viên)
  /exit                      Thoát chương trình
""".strip()


def _print_documents(engine: VKURAGEngine) -> None:
    docs = engine.list_documents()
    if not docs:
        print("Hiện chưa có tài liệu nào trong catalog.")
        return
    print(f"\nDanh sách tài liệu hiện có ({len(docs)}):")
    for idx, doc in enumerate(docs, start=1):
        year = doc.get("year") or "N/A"
        doc_type = doc.get("doc_type") or "N/A"
        major = doc.get("major") or "Chung"
        print(f"  {idx}. [{doc_type} | {year} | {major}] {doc.get('title')}")
        print(f"     File: {doc.get('source_file')}")
    print()


def main() -> None:
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )

    print("=" * 76)
    print("  VKU RAG ASSISTANT - CHAT CLI (Chặng 4)")
    print("  Gõ câu hỏi trực tiếp hoặc /help để xem danh sách lệnh.")
    print("=" * 76)

    engine = VKURAGEngine()
    audience = "sinh_vien"
    print(
        f"Đã sẵn sàng ({len(engine.list_documents())} tài liệu, "
        f"{engine.vector_store.count()} chunks). Đối tượng hiện tại: {audience}\n"
    )

    while True:
        try:
            raw = input(f"[{audience}] Bạn > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nTạm biệt!")
            break

        if not raw:
            continue

        lower = raw.lower()
        if lower in ("/exit", "/quit", "exit", "quit"):
            print("Tạm biệt!")
            break

        if lower == "/help":
            print(HELP_TEXT)
            continue

        if lower == "/list":
            _print_documents(engine)
            continue

        if lower.startswith("/audience"):
            parts = raw.split(maxsplit=1)
            arg = parts[1].strip().lower() if len(parts) > 1 else ""
            if arg in ("12", "hs12", "hoc_sinh_12"):
                audience = "hoc_sinh_12"
                print("Đã chuyển chế độ tư vấn sang: Học sinh lớp 12 (hoc_sinh_12).")
            elif arg in ("sv", "sinh_vien"):
                audience = "sinh_vien"
                print("Đã chuyển chế độ tư vấn sang: Sinh viên VKU (sinh_vien).")
            else:
                print("Cú pháp: /audience 12  hoặc  /audience sv")
            continue

        mode = "auto"
        target_doc: str | None = None
        query = raw
        if lower.startswith("/summary"):
            target = raw[len("/summary") :].strip()
            if not target:
                print("Cú pháp: /summary <tên ngành hoặc tên file>. Gõ /list để xem tài liệu.")
                continue
            mode = "summary"
            target_doc = target
            query = f"Tóm tắt tài liệu: {target}"

        try:
            meta_info, stream = engine.ask_stream(
                query=query,
                mode=mode,  # type: ignore[arg-type]
                audience=audience,
                target_doc=target_doc,
            )
            print(f"\n[VKU Assistant | mode={meta_info['mode']} | audience={meta_info['audience']}]")
            for chunk_text in stream:
                print(chunk_text, end="", flush=True)
            print("\n")

            citations = meta_info.get("citations") or []
            model_used = engine.llm.last_model_used or "N/A"
            print(f"Model: {model_used}")
            if citations:
                print("Nguồn tham khảo:")
                for idx, cit in enumerate(citations, start=1):
                    print(f"  {idx}. {cit.label}")
            print("-" * 76)
        except Exception as exc:
            print(f"\n[Lỗi] {exc}\n")


if __name__ == "__main__":
    main()

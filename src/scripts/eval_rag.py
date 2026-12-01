"""Script đánh giá tự động 6 kịch bản thực tế cho VKU RAG Engine (Chặng 4).

Cách chạy:
    .\\venv\\Scripts\\python.exe -m src.scripts.eval_rag
"""

from __future__ import annotations

import logging
import sys
import time
from dataclasses import dataclass
from typing import Literal

from src.rag import VKURAGEngine

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


@dataclass(frozen=True)
class EvalCase:
    id: int
    name: str
    query: str
    mode: Literal["auto", "qa", "summary"] = "auto"
    audience: str = "sinh_vien"


EVAL_CASES: tuple[EvalCase, ...] = (
    EvalCase(
        id=1,
        name="Q&A bảng học phần + mã môn (CS2020)",
        query=(
            "Học phần CS2020 có mấy tín chỉ, học ở học kỳ mấy, "
            "điều kiện học trước là gì và thuộc chuyên ngành/khối kiến thức nào?"
        ),
    ),
    EvalCase(
        id=2,
        name="Q&A quy chế thi (đi trễ & mức trừ điểm cảnh cáo)",
        query=(
            "Theo quy định tổ chức thi kết thúc học phần của VKU, sinh viên đi thi trễ "
            "quá bao nhiêu phút thì không được dự thi và nếu bị cảnh cáo trong phòng thi "
            "thì bị trừ bao nhiêu % điểm?"
        ),
    ),
    EvalCase(
        id=3,
        name="Q&A xung đột phiên bản (Chuẩn đầu ra ngoại ngữ 2018 vs 2024)",
        query="Chuẩn đầu ra ngoại ngữ để tốt nghiệp đại học tại VKU được quy định như thế nào?",
    ),
    EvalCase(
        id=4,
        name="Chống bịa đặt (Hallucination check - Học phí 2026)",
        query="Học phí ngành Trí tuệ nhân tạo VKU năm 2026 là bao nhiêu một tín chỉ?",
    ),
    EvalCase(
        id=5,
        name="Tóm tắt CTĐT cho học sinh lớp 12 (Ngành Trí tuệ nhân tạo)",
        query=(
            "Hãy tóm tắt tổng quan ngành Trí tuệ nhân tạo tại VKU "
            "cho học sinh lớp 12 đang tìm hiểu nguyện vọng."
        ),
        audience="hoc_sinh_12",
    ),
    EvalCase(
        id=6,
        name="Tóm tắt Quy chế (Quy định tổ chức thi kết thúc học phần)",
        query=(
            "Hãy tóm tắt những quy định quan trọng nhất sinh viên cần nhớ "
            "trong Quy định tổ chức thi kết thúc học phần."
        ),
    ),
)


def main() -> None:
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )

    print("=" * 80)
    print("VKU RAG ENGINE - ĐÁNH GIÁ 6 KỊCH BẢN THỰC TẾ (CHẶNG 4)")
    print("=" * 80)

    engine = VKURAGEngine()
    docs = engine.list_documents()
    print(f"Tổng số tài liệu trong catalog : {len(docs)}")
    print(f"Tổng số chunk trong ChromaDB   : {engine.vector_store.count()}")
    print("=" * 80)

    for case in EVAL_CASES:
        print(f"\n[CÂU {case.id}] {case.name}")
        print(f"Hỏi      : {case.query}")
        t0 = time.perf_counter()
        resp = engine.ask(
            query=case.query,
            mode=case.mode,
            audience=case.audience,
        )
        elapsed = time.perf_counter() - t0

        extra_info = ""
        if resp.mode == "summary" and resp.metadata.get("strategy"):
            extra_info = f" | strategy={resp.metadata['strategy']}"
        print(
            f"Mode     : {resp.mode} | Audience: {resp.audience} | "
            f"Model: {resp.model_used} | Thời gian: {elapsed:.2f}s{extra_info}"
        )
        print("-" * 80)
        print(resp.answer)
        print("-" * 80)
        print(f"Trích dẫn ({len(resp.citations)}):")
        for idx, cit in enumerate(resp.citations, start=1):
            print(f"  {idx}. {cit.label}")
        print("=" * 80)


if __name__ == "__main__":
    main()

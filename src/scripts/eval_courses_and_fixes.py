"""Kiểm thử 6 câu hỏi thực tế cho Structured Course Store + Định dạng Markdown/LaTeX.

Chạy:
    .\\venv\\Scripts\\python.exe -m src.scripts.eval_courses_and_fixes
"""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ingestion.course_store import CourseStore  # noqa: E402
from src.rag.engine import VKURAGEngine  # noqa: E402


def _check_markdown_cleanliness(text: str) -> list[str]:
    issues: list[str] = []
    if re.search(r"<br\s*/?>", text, re.IGNORECASE):
        issues.append("Chứa thẻ HTML <br>")
    if re.search(r"\$[^$\n]*\\(?:ge|le|times|approx|to|rightarrow|pm|neq)", text):
        issues.append("Chứa cú pháp LaTeX ($...$)")
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            if re.search(r"\[[^\]]*\|[^\]]*\]", s):
                issues.append("Chứa dấu | bên trong trích dẫn [...] trên dòng bảng")
                break
    return issues


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(name)s | %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("chromadb").setLevel(logging.WARNING)

    store = CourseStore()
    print("=" * 80)
    print("THỐNG KÊ DATA/COURSES.DB:")
    for src, cnt in store.list_counts_by_source().items():
        print(f"  - {src}: {cnt} bản ghi học phần")
    print(f"  TỔNG CỘNG: {store.count()} bản ghi")
    print("  DISTINCT:", store.list_distinct_values())
    print("=" * 80)

    engine = VKURAGEngine()

    test_cases = [
        {
            "id": 1,
            "query": "những mô học đại cương của ngành trí tuệ nhân tạo",
            "expect_course_query": True,
            "expect_min_rows": 19,
            "must_contain": ["SS1001", "ENG-ELE1", "Giáo dục thể chất", "Giáo dục quốc phòng"],
        },
        {
            "id": 2,
            "query": "những môn học của ngành trí tuệ nhân tạo kì 1",
            "expect_course_query": True,
            "expect_min_rows": 7,
            "must_contain": ["ENG-ELE1", "CS1001", "CS1002", "NS1011", "AI2010", "CS2001", "CS2002"],
        },
        {
            "id": 3,
            "query": "những môn học của ngành công nghệ thông tin học kì 1",
            "expect_course_query": True,
            "expect_min_rows": 7,
            "must_contain": ["ENG-ELE1", "DE1002", "CS1001", "CS1002", "CS2001", "CS2002", "CS2017"],
            "must_not_contain": ["AI2010", "NS1011"],
        },
        {
            "id": 4,
            "query": "những môn học 2 tín chỉ trong năm nhất ngành Trí tuệ nhân tạo",
            "expect_course_query": True,
            "expect_min_rows": 7,
            "must_contain": ["CS1001", "NS1011", "AI2010", "AI2011", "CE2003", "NS1010", "DE1002"],
        },
        {
            "id": 5,
            "query": "so sánh 2 ngành công nghệ thông tin và trí tuệ nhân tạo khác gì nhau",
            "expect_course_query": False,
            "expect_min_rows": 0,
            "must_contain": ["160", "Công nghệ thông tin", "Trí tuệ nhân tạo"],
        },
        {
            "id": 6,
            "query": "những môn nào của ngành Công nghệ thông tin yêu cầu học trước Lập trình hướng đối tượng (CS2001)?",
            "expect_course_query": True,
            "expect_min_rows": 4,
            "must_contain": ["CS2010", "CS2011", "CS2012", "AI2001"],
        },
    ]

    passed_all = 0
    for tc in test_cases:
        print("\n" + "=" * 80)
        print(f"CÂU {tc['id']}: {tc['query']}")
        res = engine.ask(tc["query"])
        is_cq = bool(res.metadata.get("course_query", False))
        rows_cnt = int(res.metadata.get("course_rows", 0))
        md_issues = _check_markdown_cleanliness(res.answer)

        missing = [kw for kw in tc["must_contain"] if kw.lower() not in res.answer.lower()]
        forbidden = [kw for kw in tc.get("must_not_contain", []) if kw.lower() in res.answer.lower()]

        ok = (
            (is_cq == tc["expect_course_query"])
            and (rows_cnt >= tc["expect_min_rows"])
            and (not missing)
            and (not forbidden)
            and (not md_issues)
        )
        if ok:
            passed_all += 1

        status = "PASS" if ok else "FAIL"
        print(
            f"STATUS: {status} | model={res.model_used} | course_query={is_cq} | "
            f"sql_rows={rows_cnt} | citations={len(res.citations)}"
        )
        if missing:
            print(f"  [!] Thiếu từ khóa: {missing}")
        if forbidden:
            print(f"  [!] Lẫn từ khóa cấm: {forbidden}")
        if md_issues:
            print(f"  [!] Lỗi Markdown/LaTeX: {md_issues}")
        print("SOURCES:")
        for cit in res.citations:
            print(f"  - {cit.label}")
        print("ANSWER:")
        print(res.answer)

    print("\n" + "=" * 80)
    print(f"TỔNG KẾT: {passed_all}/{len(test_cases)} câu PASS")
    print("=" * 80)


if __name__ == "__main__":
    main()

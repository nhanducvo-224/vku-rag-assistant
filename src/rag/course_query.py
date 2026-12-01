"""CourseQueryService: Truy vấn có cấu trúc trên ``data/courses.db`` cho mọi câu hỏi về học phần.

Luồng hoạt động:
    1. Chuẩn hóa lỗi chính tả & viết tắt phổ biến ở câu hỏi người dùng.
    2. Kiểm tra nhanh tín hiệu câu hỏi liên quan đến bảng học phần.
    3. Dùng ``GeminiLLMClient`` trích xuất bộ lọc JSON động dựa trên danh sách
       ``majors``, ``years``, ``knowledge_blocks``, ``specializations`` thực tế trong ``courses.db``.
    4. Thực thi parameterized SQL an toàn trên ``CourseStore``, gộp nhánh song ngữ thừa
       (trừ khi người dùng hỏi đích danh song ngữ) và đóng gói thành ``RetrievedChunk`` + ``Citation``.
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from src.ingestion.course_parser import normalize_ascii
from src.ingestion.course_store import CourseStore
from src.rag.llm_client import GeminiLLMClient
from src.rag.models import Citation, RetrievedChunk

logger = logging.getLogger(__name__)

_COURSE_CODE_RE = re.compile(r"\b(?:[A-Z]{2,5}[-]?\d{3,4}|[A-Z]{2,5}-[A-Z0-9]{2,6})\b")
_BILINGUAL_HINT_RE = re.compile(r"\b(?:song\s+ngu|tieng\s+nhat|tieng\s+han|nhat\s*-\s*viet|han\s*-\s*viet|anh\s*-\s*viet)\b")

# Tín hiệu câu hỏi liên quan đến bảng học phần (không dấu)
_COURSE_INTENT_PATTERNS: tuple[str, ...] = (
    r"\bmon\s+hoc\b",
    r"\bmo\s+hoc\b",
    r"\bhoc\s+phan\b",
    r"\btin\s+chi\b",
    r"\b\d+\s*tin\b",
    r"\b\d+\s*tc\b",
    r"\bhoc\s+k[yi]\b",
    r"\bk[yi]\s*[1-9]\b",
    r"\bhk\s*[1-9]\b",
    r"\bnam\s+(?:nhat|hai|ba|tu|bon|nam|cuoi|[1-5])\b",
    r"\bdai\s+cuong\b",
    r"\bbo\s+tro\b",
    r"\bco\s+so\s+nganh\b",
    r"\bchuyen\s+nganh\b",
    r"\bthuc\s+tap\b",
    r"\bdo\s+an\b",
    r"\btien\s+quyet\b",
    r"\bhoc\s+truoc\b",
    r"\bsong\s+hanh\b",
    r"\bbat\s+buoc\b",
    r"\btu\s+chon\b",
    r"\bthuc\s+hanh\b",
    r"\bly\s+thuyet\b",
    r"\bmon\s+nao\b",
    r"\bnhung\s+mon\b",
    r"\bdanh\s+sach\s+mon\b",
)


_YEAR_WORD_MAP: dict[str, int] = {
    "nhat": 1,
    "1": 1,
    "hai": 2,
    "2": 2,
    "ba": 3,
    "3": 3,
    "tu": 4,
    "bon": 4,
    "4": 4,
    "nam": 5,
    "5": 5,
}
_TERM_IN_YEAR_RE = re.compile(
    r"(?i)\b(?:học\s*)?k[ỳì]\s*([12])\s*(?:của\s*)?năm\s*(nhất|hai|ba|tư|bốn|năm|[1-5])\b"
)


def _replace_term_in_year(match: re.Match[str]) -> str:
    term = int(match.group(1))
    year_word = normalize_ascii(match.group(2))
    year_num = _YEAR_WORD_MAP.get(year_word)
    if not year_num:
        return match.group(0)
    abs_sem = (year_num - 1) * 2 + term
    return f"học kỳ {abs_sem}"


def normalize_user_query(query: str) -> str:
    """Chuẩn hóa lỗi chính tả, viết tắt học vụ và 'kỳ X năm Y' -> 'học kỳ Z'."""
    text = _TERM_IN_YEAR_RE.sub(_replace_term_in_year, query.strip())
    replacements: tuple[tuple[str, str], ...] = (
        (r"(?i)\bmô\s+học\b", "môn học"),
        (r"(?i)\bmo\s+hoc\b", "môn học"),
        (r"(?i)\bhọc\s+kì\b", "học kỳ"),
        (r"(?i)\bkì\s*([1-9])\b", r"học kỳ \1"),
        (r"(?i)\bkỳ\s*([1-9])\b", r"học kỳ \1"),
        (r"(?i)\bhk\s*([1-9])\b", r"học kỳ \1"),
        (r"(?i)\bcntt\b", "Công nghệ thông tin"),
        (r"(?i)\bttnt\b", "Trí tuệ nhân tạo"),
        (r"(?i)\bcđr\b", "chuẩn đầu ra"),
        (r"(?i)\bcdr\b", "chuẩn đầu ra"),
        (r"(?i)\bctđt\b", "chương trình đào tạo"),
        (r"(?i)\bctdt\b", "chương trình đào tạo"),
    )
    for pattern, repl in replacements:
        text = re.sub(pattern, repl, text)
    return re.sub(r"\s+", " ", text).strip()


@dataclass
class CourseQueryResult:
    """Kết quả xử lý của ``CourseQueryService`` cho một truy vấn."""

    is_course_query: bool = False
    need_unstructured_rag: bool = False
    chunks: list[RetrievedChunk] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    total_rows: int = 0
    filters_used: dict[str, Any] = field(default_factory=dict)


class CourseQueryService:
    """Chuyển đổi câu hỏi ngôn ngữ tự nhiên -> bộ lọc JSON -> truy vấn SQL trên ``courses.db``."""

    def __init__(
        self,
        course_store: CourseStore | None = None,
        llm_client: GeminiLLMClient | None = None,
    ) -> None:
        self.course_store = course_store or CourseStore()
        self.llm = llm_client
        self._distinct_cache: dict[str, list[str]] | None = None

    def refresh(self) -> None:
        """Làm mới cache giá trị danh mục từ ``courses.db``."""
        self._distinct_cache = None

    def _get_distinct_values(self) -> dict[str, list[str]]:
        if self._distinct_cache is None:
            self._distinct_cache = self.course_store.list_distinct_values()
        return self._distinct_cache

    @staticmethod
    def _looks_like_course_query(normalized_query: str) -> bool:
        if _COURSE_CODE_RE.search(normalized_query):
            return True
        folded = normalize_ascii(normalized_query)
        return any(re.search(pat, folded) for pat in _COURSE_INTENT_PATTERNS)

    def resolve(
        self,
        query: str,
        sidebar_filters: dict[str, Any] | None = None,
    ) -> CourseQueryResult:
        """Kiểm tra và thực thi truy vấn bảng học phần nếu phù hợp."""
        if self.llm is None:
            return CourseQueryResult(is_course_query=False)

        # Nếu người dùng đang khóa lọc vào quy chế / thông báo -> không chạy truy vấn bảng CTĐT
        sf = sidebar_filters or {}
        if sf.get("doc_type") and str(sf["doc_type"]).strip().lower() != "ctdt":
            return CourseQueryResult(is_course_query=False)

        if self.course_store.count() == 0:
            return CourseQueryResult(is_course_query=False)

        normalized_q = normalize_user_query(query)
        if not self._looks_like_course_query(normalized_q):
            return CourseQueryResult(is_course_query=False)

        extracted = self._extract_filters_via_llm(normalized_q)
        if not extracted or not extracted.get("is_course_query"):
            return CourseQueryResult(is_course_query=False)

        # Áp dụng bộ lọc từ Sidebar nếu câu hỏi chưa chỉ rõ
        if sf.get("major") and not extracted.get("majors"):
            extracted["majors"] = [str(sf["major"])]
        if sf.get("year") and not extracted.get("years"):
            extracted["years"] = [str(sf["year"])]
        if sf.get("source_file"):
            extracted["source_file"] = str(sf["source_file"])

        # Hậu xử lý an toàn: nếu LLM vẫn trả cả semesters=[1|2] và academic_years=[N] -> quy đổi học kỳ tuyệt đối
        sems = extracted.get("semesters") or []
        ays = extracted.get("academic_years") or []
        if len(sems) == 1 and len(ays) == 1 and sems[0] in (1, 2) and 1 <= int(ays[0]) <= 5:
            extracted["semesters"] = [(int(ays[0]) - 1) * 2 + int(sems[0])]
            extracted["academic_years"] = []

        # Nếu có requires_prior_course là tên môn (vd: "Lập trình hướng đối tượng") -> tra ra mã HP
        req_prior = extracted.get("requires_prior_course")
        if req_prior and not _COURSE_CODE_RE.search(str(req_prior)):
            resolved_code = self._resolve_course_code_by_name(str(req_prior), extracted.get("majors"))
            if resolved_code:
                extracted["requires_prior_course"] = resolved_code

        rows = self.course_store.query_courses(extracted)

        # Gộp các dòng trùng lặp ở nhánh song ngữ nếu người dùng không hỏi đích danh song ngữ
        if rows and not extracted.get("specializations") and not _BILINGUAL_HINT_RE.search(normalize_ascii(normalized_q)):
            rows = self._dedupe_bilingual_rows(rows)

        chunks, citations = self._format_results(rows, extracted)
        return CourseQueryResult(
            is_course_query=True,
            need_unstructured_rag=bool(extracted.get("need_unstructured_rag", False)),
            chunks=chunks,
            citations=citations,
            total_rows=len(rows),
            filters_used=extracted,
        )

    # --------------------------------------------------------- LLM extraction
    def _extract_filters_via_llm(self, normalized_query: str) -> dict[str, Any] | None:
        distinct = self._get_distinct_values()
        # Rút gọn danh mục metadata đưa vào prompt (chỉ giữ majors & knowledge_blocks gọn gàng)
        system_prompt = (
            "Trích xuất bộ lọc JSON cho truy vấn bảng học phần VKU. CHỈ trả về JSON hợp lệ.\n"
            f"- majors: {json.dumps(distinct['majors'], ensure_ascii=False)}\n"
            f"- knowledge_blocks: {json.dumps(distinct['knowledge_blocks'], ensure_ascii=False)}\n"
            "QUY TẮC:\n"
            "1. is_course_query=true khi hỏi danh sách/lọc/tra cứu môn học, tín chỉ, học kỳ, năm học, khối kiến thức, học trước/tiên quyết. "
            "is_course_query=false nếu hỏi quy chế thi, chuẩn đầu ra, học phí hoặc so sánh tổng quan 2 ngành.\n"
            "2. Ánh xạ chính xác tên ngành từ majors (vd: 'trí tuệ nhân tạo' -> ['Trí tuệ nhân tạo'], KHÔNG chọn ngành Robot trừ khi người dùng nêu rõ Robot).\n"
            "3. Quy đổi học kỳ: HK1 năm 1=1, HK2 năm 1=2, ..., HK1 năm 3=5, HK2 năm 3=6. Nếu đã có semesters thì để academic_years=[]. "
            "'năm nhất/1'->academic_years=[1], 'năm cuối'->[4,5].\n"
            "4. Hỏi 'những môn yêu cầu học trước X' -> requires_prior_course=mã/tên X, KHÔNG điền X vào course_codes/course_name_keywords.\n"
            "5. need_unstructured_rag=true nếu hỏi thêm cả thông tin ngoài bảng môn học (quy chế, mục tiêu, việc làm).\n"
            'JSON: {"is_course_query":bool,"majors":[],"years":[],"semesters":[],"academic_years":[],'
            '"knowledge_blocks":[],"specializations":[],"course_types":[],"total_credits":null,'
            '"has_practice":null,"course_codes":[],"course_name_keywords":[],"requires_prior_course":null,'
            '"need_unstructured_rag":false}'
        )
        try:
            raw_text, _ = self.llm.generate(
                system_prompt=system_prompt,
                user_prompt=f"Câu hỏi: {normalized_query}",
                temperature=0.0,
                response_mime_type="application/json",
                thinking_budget=0,
            )
            cleaned = raw_text.strip()
            if cleaned.startswith("```"):
                cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
                cleaned = re.sub(r"\s*```$", "", cleaned)
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                logger.info("CourseQueryService extracted filters: %s", parsed)
                return parsed
        except Exception as exc:
            logger.warning("CourseQueryService không parse được JSON bộ lọc (%s) -> fallback RAG.", exc)
        return None

    # ---------------------------------------------------------------- helpers
    def _resolve_course_code_by_name(self, name_kw: str, majors: list[str] | None = None) -> str | None:
        matches = self.course_store.query_courses(
            {"majors": majors or [], "course_name_keywords": [name_kw]}
        )
        for row in matches:
            code = str(row.get("course_code") or "").strip()
            if code:
                return code
        return None

    @staticmethod
    def _dedupe_bilingual_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Loại bỏ các dòng học phần lặp lại ở nhánh song ngữ khi đã có dòng nhánh chuẩn."""
        standard_rows: list[dict[str, Any]] = []
        bilingual_rows: list[dict[str, Any]] = []
        for r in rows:
            spec_norm = normalize_ascii(str(r.get("specialization") or ""))
            if "song ngu" in spec_norm:
                bilingual_rows.append(r)
            else:
                standard_rows.append(r)

        seen_keys: set[tuple[Any, ...]] = set()
        result: list[dict[str, Any]] = []

        for r in standard_rows:
            key = (
                r["source_file"],
                r["course_code"],
                r["course_name"],
                r["semester"],
                r["knowledge_block"],
                r["specialization"],
            )
            if key not in seen_keys:
                seen_keys.add(key)
                result.append(r)

        # Chỉ giữ môn từ nhánh song ngữ nếu chưa xuất hiện ở nhánh chuẩn (vd: Tiếng Nhật nâng cao, Tiếng Hàn DN)
        standard_sig = {
            (r["source_file"], r["course_code"], r["course_name"], r["semester"], r["prior_courses"])
            for r in result
        }
        for r in bilingual_rows:
            sig = (r["source_file"], r["course_code"], r["course_name"], r["semester"], r["prior_courses"])
            if sig not in standard_sig:
                standard_sig.add(sig)
                result.append(r)

        return result

    @staticmethod
    def _format_results(
        rows: list[dict[str, Any]],
        filters: dict[str, Any],
    ) -> tuple[list[RetrievedChunk], list[Citation]]:
        """Đóng gói kết quả SQL thành danh sách ``RetrievedChunk`` và ``Citation`` chuẩn."""
        if not rows:
            summary_text = (
                "KẾT QUẢ TRUY VẤN TỪ CƠ SỞ DỮ LIỆU HỌC PHẦN (courses.db):\n"
                f"- Bộ lọc đã áp dụng: {json.dumps(filters, ensure_ascii=False)}\n"
                "- Tổng số học phần tìm thấy: 0 học phần.\n"
                "Không có học phần nào thỏa mãn đồng thời các điều kiện trên trong các CTĐT hiện có."
            )
            return [
                RetrievedChunk(
                    chunk_id="courses_db_empty",
                    text=summary_text,
                    score=1.0,
                    metadata={
                        "source_file": "courses.db",
                        "title": "Cơ sở dữ liệu bảng học phần CTĐT VKU",
                        "doc_type": "ctdt",
                        "section": "Phụ lục A - Bảng học phần",
                    },
                )
            ], []

        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            grouped[r["source_file"]].append(r)

        chunks: list[RetrievedChunk] = []
        citations: list[Citation] = []

        for source_file, group_rows in grouped.items():
            first = group_rows[0]
            title = first["title"]
            major = first["major"]
            year = first["year"]

            lines: list[str] = [
                f"DỮ LIỆU CHÍNH XÁC TỪ PHỤ LỤC A — {title} (Ngành: {major}, Khóa: {year})",
                f"Tổng số học phần khớp điều kiện: {len(group_rows)} học phần.",
                "",
                "| STT | Mã HP | Tên học phần | LT | TH | Tổng TC | Loại HP | Học kỳ | Năm học | Khối kiến thức | Chuyên ngành / Nhóm | Học trước / Tiên quyết |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]

            for idx, r in enumerate(group_rows, start=1):
                code = r["course_code"] or "—"
                name = r["course_name"]
                lt = f"{r['theory_credits']:g}" if r["theory_credits"] else "0"
                th = f"{r['practice_credits']:g}" if r["practice_credits"] else "0"
                tot = r["credits_raw"] or f"{r['total_credits']:g}"
                ctype = r["course_type"] or "—"
                sem = str(r["semester"]) if r["semester"] is not None else "—"
                ay = f"Năm {r['academic_year']}" if r["academic_year"] is not None else "—"
                kb = r["knowledge_block"] or "—"
                spec_parts = [p for p in (r["specialization"], r["sub_group"]) if p and p != "Chung"]
                spec_str = " - ".join(spec_parts) if spec_parts else "Chung"

                cond_parts: list[str] = []
                if r["prerequisites"]:
                    cond_parts.append(f"TQ: {r['prerequisites']}")
                if r["prior_courses"]:
                    cond_parts.append(f"HT: {r['prior_courses']}")
                if r["corequisites"]:
                    cond_parts.append(f"SH: {r['corequisites']}")
                cond_str = "; ".join(cond_parts) if cond_parts else "—"

                lines.append(
                    f"| {idx} | {code} | {name} | {lt} | {th} | {tot} | {ctype} | {sem} | {ay} | {kb} | {spec_str} | {cond_str} |"
                )

            table_text = "\n".join(lines)
            source_url = ""
            try:
                from src.ingestion.metadata import MetadataCatalog
                cat_entry = MetadataCatalog().documents.get(source_file)
                if cat_entry:
                    source_url = str(cat_entry.get("source_url") or "")
            except Exception:
                source_url = ""

            meta = {
                "source_file": source_file,
                "title": title,
                "doc_type": "ctdt",
                "year": year,
                "year_type": "khoa_tuyen_sinh",
                "major": major,
                "section": "Phụ lục A - Bảng học phần",
                "source_url": source_url,
            }
            chunks.append(
                RetrievedChunk(
                    chunk_id=f"courses_db::{source_file}",
                    text=table_text,
                    score=1.0,
                    metadata=meta,
                )
            )
            citations.append(
                Citation(
                    source_file=source_file,
                    title=title,
                    doc_type="ctdt",
                    year=year,
                    major=major,
                    location="Phụ lục A - Bảng học phần",
                    source_url=source_url,
                )
            )

        return chunks, citations

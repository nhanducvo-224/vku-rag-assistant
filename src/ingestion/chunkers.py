"""Kiến trúc Chunker kế thừa theo loại tài liệu (Strategy Pattern + Factory).

Cấu trúc:
    * ``BaseChunker`` — lớp cơ sở định nghĩa giao diện ``chunk(doc, meta)``.
    * ``CTDTChunker`` — tách phần mô tả tổng quan (A, B, C, D) và bảng học phần
      (Phụ lục A); khi chia bảng luôn lặp lại tiêu đề cột và gắn ngữ cảnh
      ``[Tên CTĐT | Phụ lục A | Khối kiến thức / Chuyên ngành hiện tại]``.
    * ``QuyCheChunker`` — chuẩn hóa thẻ phân trang (kể cả biến thể lỗi OCR như
      ``--- TRANG X -->``), lọc số trang đứng lẻ, cắt theo ``Chương``/``Phụ lục``
      -> ``Điều`` kèm header ``[Tên văn bản | Chương | Điều | Trang]``.
    * ``GeneralMarkdownChunker`` — dự phòng cho thông báo / văn bản crawl sau này.
    * ``ChunkerFactory`` — chọn chunker phù hợp theo ``doc_type`` (có thể đăng ký
      thêm bằng ``ChunkerFactory.register(...)``).
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from typing import ClassVar

from src import config
from src.ingestion.models import Chunk, DocumentMetadata, MetadataValue, SourceDocument
from src.ingestion.text_splitter import (
    TABLE_SEP_RE,
    Line,
    LineSplitter,
    annotate_tables,
    is_table_line,
    split_row,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers dùng chung
# ---------------------------------------------------------------------------
_PAGE_MARKER_RE = re.compile(
    r"^\s*(?:<!--|---)\s*TRANG\s*(\d+)\s*(?:-->|---)\s*$",
    re.IGNORECASE,
)
_STANDALONE_PAGE_NUM_RE = re.compile(r"^\s*\d{1,3}\s*$")
_HR_RE = re.compile(r"^\s*[-*_]{3,}\s*$")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_md(text: str) -> str:
    """Bỏ ký hiệu Markdown/HTML để lấy nhãn ngữ cảnh sạch."""
    text = _HTML_TAG_RE.sub(" ", text)
    text = re.sub(r"^[#>\s]+", "", text)
    text = text.replace("**", "").replace("__", "").replace("*", "")
    return re.sub(r"\s+", " ", text).strip()


def _format_header(*parts: str) -> str:
    clean_parts = [p.strip() for p in parts if p and p.strip()]
    return "[" + " | ".join(clean_parts) + "]"


def _format_page_range(pages: list[int]) -> str:
    if not pages:
        return ""
    lo, hi = min(pages), max(pages)
    return f"Trang {lo}" if lo == hi else f"Trang {lo}-{hi}"


def _extract_pages(lines: list[Line]) -> list[int]:
    return [ln.page for ln in lines if ln.page is not None and not ln.carried]


# ---------------------------------------------------------------------------
# BaseChunker
# ---------------------------------------------------------------------------
class BaseChunker(ABC):
    """Lớp cơ sở cho mọi bộ cắt đoạn tài liệu."""

    def __init__(
        self,
        chunk_size: int = config.CHUNK_SIZE,
        chunk_overlap: int = config.CHUNK_OVERLAP,
        min_chunk_chars: int = config.MIN_CHUNK_CHARS,
    ) -> None:
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.min_chunk_chars = min_chunk_chars

    @abstractmethod
    def chunk(self, doc: SourceDocument, meta: DocumentMetadata) -> list[Chunk]:
        """Cắt tài liệu thành danh sách ``Chunk`` sẵn sàng embed."""

    def _make_splitter(self, header: str) -> LineSplitter:
        """Tính ngân sách ký tự cho phần thân sau khi trừ độ dài header ngữ cảnh."""
        body_budget = max(400, self.chunk_size - len(header) - 2)
        return LineSplitter(max_chars=body_budget, overlap_chars=self.chunk_overlap)


# ---------------------------------------------------------------------------
# CTDTChunker
# ---------------------------------------------------------------------------
class CTDTChunker(BaseChunker):
    """Chunker chuyên biệt cho Chương trình Đào tạo (CTĐT).

    * Phần mô tả tổng quan được cắt theo các mục lớn ``A.``, ``B.``, ``C.``, ``D.``.
    * Phần ``Phụ lục A`` (danh sách học phần) tách riêng, theo dõi cấu trúc
      ``Khối kiến thức -> Chuyên ngành/Định hướng -> Nhóm học phần`` ngay trong
      bảng Markdown. Khi chia bảng thành nhiều chunk, luôn lặp lại dòng tiêu đề
      cột của bảng và dán header ngữ cảnh lên đầu mỗi chunk.
    """

    _MAJOR_SECTION_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"^(?:#+\s*)?([A-H])\.\s+([A-ZĐÀ-Ỹ0-9\s,–\-()]{4,})$"
    )
    _APPENDIX_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"^(?:#+\s*)?(Phụ lục\s+[A-Z0-9IVX]+[^\n]*)$",
        re.IGNORECASE,
    )
    _ROMAN_RE: ClassVar[re.Pattern[str]] = re.compile(r"^[IVX]+\.?$")
    _SUBBLOCK_RE: ClassVar[re.Pattern[str]] = re.compile(r"^[IVX]+\.?\d+[a-z]?\.?$", re.IGNORECASE)
    _SPEC_KEYWORDS_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"^(?:định hướng\s*/?\s*)?chuyên ngành\b|^định hướng\b", re.IGNORECASE
    )
    _TOTAL_ROW_RE: ClassVar[re.Pattern[str]] = re.compile(r"^tổng(\s+cộng)?:?$", re.IGNORECASE)

    def chunk(self, doc: SourceDocument, meta: DocumentMetadata) -> list[Chunk]:
        raw_lines = doc.text.splitlines()
        appendix_idx = self._find_appendix_start(raw_lines)

        chunks: list[Chunk] = []
        if appendix_idx is None:
            chunks.extend(self._chunk_overview(raw_lines, meta))
        else:
            chunks.extend(self._chunk_overview(raw_lines[:appendix_idx], meta))
            chunks.extend(self._chunk_appendix(raw_lines[appendix_idx:], meta))
        return chunks

    def _find_appendix_start(self, raw_lines: list[str]) -> int | None:
        for idx, line in enumerate(raw_lines):
            if self._APPENDIX_RE.match(line.strip()):
                return idx
        return None

    # ----- Phần tổng quan (A, B, C, D) -----------------------------------
    def _chunk_overview(self, raw_lines: list[str], meta: DocumentMetadata) -> list[Chunk]:
        sections: list[tuple[str, list[str]]] = []
        current_title = "Thông tin chung"
        current_buf: list[str] = []

        for raw in raw_lines:
            stripped = raw.strip()
            match = self._MAJOR_SECTION_RE.match(stripped)
            if match:
                if any(ln.strip() for ln in current_buf):
                    sections.append((current_title, current_buf))
                current_title = f"{match.group(1)}. {match.group(2).strip()}"
                current_buf = [raw]
            else:
                current_buf.append(raw)

        if any(ln.strip() for ln in current_buf):
            sections.append((current_title, current_buf))

        chunks: list[Chunk] = []
        for sec_title, sec_lines in sections:
            header = _format_header(meta.title, sec_title)
            annotated = annotate_tables([Line(text=ln) for ln in sec_lines])
            groups = self._make_splitter(header).split(annotated)
            for idx, group in enumerate(groups, start=1):
                body = "\n".join(ln.text for ln in group).strip()
                if not body:
                    continue
                extra: dict[str, MetadataValue] = {
                    "section": sec_title,
                    "part": idx,
                    "total_parts": len(groups),
                }
                chunks.append(Chunk(text=f"{header}\n{body}", chunk_type="overview", extra=extra))
        return chunks

    # ----- Phần Phụ lục A (bảng học phần) --------------------------------
    def _chunk_appendix(self, raw_lines: list[str], meta: DocumentMetadata) -> list[Chunk]:
        appendix_title = _strip_md(raw_lines[0]) if raw_lines else "Phụ lục A"
        short_appendix = re.match(r"^(Phụ lục\s+[A-Z0-9IVX]+)", appendix_title, re.IGNORECASE)
        appendix_label = short_appendix.group(1) if short_appendix else "Phụ lục A"

        # Tách bảng học phần và phần ghi chú sau bảng (nếu có)
        table_lines: list[str] = []
        trailing_notes: list[str] = []
        in_table = False
        for raw in raw_lines[1:]:
            if is_table_line(raw):
                in_table = True
                table_lines.append(raw)
            elif in_table:
                if raw.strip():
                    trailing_notes.append(raw.strip())
            elif raw.strip():
                # Dòng giới thiệu ngắn trước bảng (hiếm gặp)
                trailing_notes.append(raw.strip())

        if not table_lines:
            header = _format_header(meta.title, appendix_label)
            body = "\n".join(raw_lines).strip()
            return [Chunk(text=f"{header}\n{body}", chunk_type="course_table", extra={"section": appendix_title})]

        # Xác định header của bảng (thường 2 dòng tiêu đề + 1 dòng kẻ ---)
        header_count = 1
        if len(table_lines) > 1 and TABLE_SEP_RE.match(table_lines[1].strip()):
            header_count = 2
            first_cells = split_row(table_lines[0])
            if len(table_lines) > 2 and first_cells and first_cells[0]:
                if split_row(table_lines[2])[0] == first_cells[0]:
                    header_count = 3
        table_header = table_lines[:header_count]
        data_rows = table_lines[header_count:]

        # Gom các dòng dữ liệu theo ngữ cảnh (Khối kiến thức / Chuyên ngành / Nhóm)
        state = {"block": "", "subblock": "", "spec": "", "subgroup": ""}
        segments: list[tuple[str, str, list[str]]] = []  # (context_label, spec_name, rows)
        current_rows: list[str] = []
        current_ctx = ""
        current_spec = ""
        has_course_rows = False

        def _build_ctx() -> str:
            parts: list[str] = []
            if state["block"]:
                parts.append(state["block"])
            if state["spec"]:
                parts.append(state["spec"])
            elif state["subblock"]:
                parts.append(state["subblock"])
            if state["subgroup"]:
                parts.append(state["subgroup"])
            return " > ".join(parts) if parts else appendix_title

        def _flush_segment() -> None:
            nonlocal current_rows, has_course_rows
            if current_rows:
                segments.append((current_ctx or _build_ctx(), current_spec, current_rows))
                current_rows = []
                has_course_rows = False

        for row in data_rows:
            cells = split_row(row)
            col0 = cells[0] if len(cells) > 0 else ""
            col1 = cells[1] if len(cells) > 1 else ""
            col2 = cells[2] if len(cells) > 2 else ""

            # Dòng tổng cộng ở cuối bảng -> giữ vào đoạn hiện tại
            if self._TOTAL_ROW_RE.match(col0) or self._TOTAL_ROW_RE.match(col1):
                current_rows.append(row)
                continue

            # Dòng nhóm / khối kiến thức: col2 (tên học phần) trống và col1 không trống
            if col1 and not col2:
                is_spec = bool(self._SPEC_KEYWORDS_RE.search(col1))
                is_major_block = bool(self._ROMAN_RE.match(col0))
                is_subblock = bool(self._SUBBLOCK_RE.match(col0))

                # Khi đã có dòng học phần ở nhóm trước và chuyển sang khối/chuyên ngành/nhóm mới -> ngắt segment
                if has_course_rows and current_rows:
                    _flush_segment()

                if is_major_block:
                    state["block"] = col1
                    state["subblock"] = ""
                    state["spec"] = ""
                    state["subgroup"] = ""
                elif is_spec:
                    state["spec"] = col1
                    state["subgroup"] = ""
                elif is_subblock:
                    state["subblock"] = col1
                    state["spec"] = ""
                    state["subgroup"] = ""
                else:
                    state["subgroup"] = col1

                current_ctx = _build_ctx()
                current_spec = state["spec"]
                current_rows.append(row)
            else:
                if not current_ctx:
                    current_ctx = _build_ctx()
                current_rows.append(row)
                has_course_rows = True

        _flush_segment()

        # Gắn ghi chú cuối bảng vào segment cuối cùng
        if trailing_notes and segments:
            last_ctx, last_spec, last_rows = segments[-1]
            segments[-1] = (last_ctx, last_spec, last_rows)

        chunks: list[Chunk] = []
        table_header_text = "\n".join(table_header)

        for seg_idx, (ctx_label, spec_name, rows) in enumerate(segments):
            header = _format_header(meta.title, appendix_label, ctx_label)
            body_budget = max(450, self.chunk_size - len(header) - len(table_header_text) - 4)

            # Chia nhóm dòng theo ngân sách ký tự, luôn lặp lại table_header
            row_groups: list[list[str]] = []
            buf: list[str] = []
            buf_size = 0
            for row in rows:
                row_len = len(row) + 1
                if buf and buf_size + row_len > body_budget:
                    row_groups.append(buf)
                    buf = []
                    buf_size = 0
                buf.append(row)
                buf_size += row_len
            if buf:
                row_groups.append(buf)

            for part_idx, rgroup in enumerate(row_groups, start=1):
                body = f"{table_header_text}\n" + "\n".join(rgroup)
                if trailing_notes and seg_idx == len(segments) - 1 and part_idx == len(row_groups):
                    body = f"{body}\n\n" + "\n".join(trailing_notes)
                extra: dict[str, MetadataValue] = {
                    "section": appendix_label,
                    "knowledge_block": ctx_label,
                    "specialization": spec_name or "Chung",
                    "part": part_idx,
                    "total_parts": len(row_groups),
                }
                chunks.append(Chunk(text=f"{header}\n{body}", chunk_type="course_table", extra=extra))

        return chunks


# ---------------------------------------------------------------------------
# QuyCheChunker
# ---------------------------------------------------------------------------
class QuyCheChunker(BaseChunker):
    """Chunker chuyên biệt cho Quy chế / Quy định / Quyết định hành chính VKU.

    * Chuẩn hóa mọi dạng thẻ phân trang (``<!-- TRANG X -->``, ``--- TRANG X -->``...).
    * Loại bỏ số trang đứng lẻ và đường kẻ phân trang ``---``.
    * Theo dõi phân cấp ``Chương`` / ``Phụ lục`` -> ``Điều``.
    * Cắt chunk theo từng ``Điều``; nếu một Điều quá dài thì chia nhỏ theo dòng
      (giữ tiêu đề bảng / overlap nhẹ) và luôn gắn header
      ``[Tên văn bản | Chương | Điều | Trang]`` ở đầu mỗi chunk.
    """

    _CHAPTER_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"^(?:#+\s*)?(?:\*{1,2})?(Chương\s+[IVX0-9]+(?:\s*[.:–\-]\s*.*)?)(?:\*{1,2})?$",
        re.IGNORECASE,
    )
    _APPENDIX_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"^(?:#+\s*)?(?:\*{1,2})?(Phụ lục\s+[IVX0-9A-Z]+(?:\s*[.:–\-]\s*.*)?)(?:\*{1,2})?$",
        re.IGNORECASE,
    )
    _ARTICLE_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"^(?:#+\s*)?(?:\*{1,2})?(Điều\s+\d+\.?\s*[^\n]*)$",
        re.IGNORECASE,
    )
    _SUBSECTION_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"^#{2,4}\s+(\d+\.\d+\.?\s+.+)$"
    )

    def chunk(self, doc: SourceDocument, meta: DocumentMetadata) -> list[Chunk]:
        cleaned_lines = self._normalize_pages(doc.text)
        blocks = self._segment_hierarchy(cleaned_lines)

        chunks: list[Chunk] = []
        for chapter, article, lines in blocks:
            if not any(not ln.is_blank for ln in lines):
                continue
            annotated = annotate_tables(lines)
            # Ước lượng header để tính ngân sách ký tự
            sample_pages = _extract_pages(annotated)
            sample_header = _format_header(meta.title, chapter, article, _format_page_range(sample_pages))
            groups = self._make_splitter(sample_header).split(annotated)

            for part_idx, group in enumerate(groups, start=1):
                pages = _extract_pages(group)
                page_label = _format_page_range(pages)
                header = _format_header(meta.title, chapter, article, page_label)
                body = "\n".join(ln.text for ln in group).strip()
                if not body:
                    continue
                extra: dict[str, MetadataValue] = {
                    "chapter": chapter or "Phần mở đầu",
                    "article": article or "",
                    "page_start": min(pages) if pages else 0,
                    "page_end": max(pages) if pages else 0,
                    "part": part_idx,
                    "total_parts": len(groups),
                }
                chunk_type = "article" if article else "section"
                chunks.append(Chunk(text=f"{header}\n{body}", chunk_type=chunk_type, extra=extra))

        return chunks

    @staticmethod
    def _normalize_pages(text: str) -> list[Line]:
        """Gắn số trang cho từng dòng, bỏ thẻ phân trang, số trang đứng lẻ và đường kẻ ``---``."""
        lines: list[Line] = []
        current_page: int | None = None
        just_saw_marker = False

        for raw in text.splitlines():
            marker = _PAGE_MARKER_RE.match(raw)
            if marker:
                current_page = int(marker.group(1))
                just_saw_marker = True
                continue

            if _HR_RE.match(raw):
                continue

            if not raw.strip():
                if lines and not lines[-1].is_blank:
                    lines.append(Line(text="", page=current_page))
                continue

            # Số trang đứng lẻ (vd dòng chỉ có "2", "3", "19", "22" ngay sau thẻ phân trang)
            if _STANDALONE_PAGE_NUM_RE.match(raw):
                just_saw_marker = False
                continue

            just_saw_marker = False
            lines.append(Line(text=raw, page=current_page))

        return lines

    def _segment_hierarchy(self, lines: list[Line]) -> list[tuple[str, str, list[Line]]]:
        """Tách danh sách dòng theo cấu trúc ``Chương`` / ``Phụ lục`` -> ``Điều``."""
        blocks: list[tuple[str, str, list[Line]]] = []
        current_chapter = ""
        current_article = ""
        current_buf: list[Line] = []

        def _flush() -> None:
            nonlocal current_buf
            if any(not ln.is_blank for ln in current_buf):
                blocks.append((current_chapter, current_article, current_buf))
            current_buf = []

        i = 0
        n = len(lines)
        while i < n:
            ln = lines[i]
            stripped = ln.text.strip()

            # 1. Chương hoặc Phụ lục
            chap_match = self._CHAPTER_RE.match(stripped) or self._APPENDIX_RE.match(stripped)
            if chap_match and not is_table_line(stripped):
                _flush()
                chap_label = _strip_md(chap_match.group(1)).rstrip(".")
                # Nếu dòng kế tiếp (không trống) là tên tiêu đề Chương/Phụ lục (viết hoa hoặc heading, không phải Điều)
                j = i + 1
                while j < n and lines[j].is_blank:
                    j += 1
                if j < n:
                    nxt_clean = _strip_md(lines[j].text)
                    is_subtitle = (
                        nxt_clean
                        and not self._ARTICLE_RE.match(lines[j].text.strip())
                        and not self._CHAPTER_RE.match(lines[j].text.strip())
                        and not self._APPENDIX_RE.match(lines[j].text.strip())
                        and not is_table_line(lines[j].text)
                        and (nxt_clean.isupper() or lines[j].text.lstrip().startswith("#"))
                        and len(nxt_clean) <= 120
                    )
                    if is_subtitle:
                        chap_label = f"{chap_label}: {nxt_clean}"
                        i = j  # tiêu thụ luôn dòng tiêu đề phụ
                current_chapter = chap_label
                current_article = ""
                i += 1
                continue

            # 2. Điều
            art_match = self._ARTICLE_RE.match(stripped)
            if art_match and not is_table_line(stripped):
                _flush()
                art_clean = _strip_md(art_match.group(1))
                # Cắt gọn tiêu đề Điều nếu Điều viết liền nội dung trên cùng 1 dòng (vd: "Điều 1. Ban hành kèm theo...")
                short_title = re.match(r"^(Điều\s+\d+\.?\s*[^.]{0,80})", art_clean, re.IGNORECASE)
                current_article = short_title.group(1).strip().rstrip(".") if short_title else art_clean[:80]
                current_buf.append(ln)
                i += 1
                continue

            # 3. Mục con trong Phụ lục (khi không có Điều, vd: ### 1.1. ..., #### 2.1. ...)
            if current_chapter.lower().startswith("phụ lục") and not current_article:
                sub_match = self._SUBSECTION_RE.match(stripped)
                if sub_match:
                    _flush()
                    current_buf.append(ln)
                    i += 1
                    continue

            current_buf.append(ln)
            i += 1

        _flush()
        return blocks


# ---------------------------------------------------------------------------
# GeneralMarkdownChunker
# ---------------------------------------------------------------------------
class GeneralMarkdownChunker(BaseChunker):
    """Chunker dự phòng cho thông báo, hướng dẫn, văn bản crawl không theo mẫu Chương/Điều.

    Cắt theo heading Markdown (``#``, ``##``, ``###``), theo dõi breadcrumb tiêu đề
    và fallback chia theo dòng/bảng bằng ``LineSplitter``.
    """

    _HEADING_RE: ClassVar[re.Pattern[str]] = re.compile(r"^(#{1,3})\s+(.+)$")

    def chunk(self, doc: SourceDocument, meta: DocumentMetadata) -> list[Chunk]:
        cleaned = QuyCheChunker._normalize_pages(doc.text)
        sections: list[tuple[str, list[Line]]] = []
        heading_stack: dict[int, str] = {}
        current_label = "Nội dung"
        buf: list[Line] = []

        for ln in cleaned:
            match = self._HEADING_RE.match(ln.text.strip())
            if match:
                if any(not x.is_blank for x in buf):
                    sections.append((current_label, buf))
                    buf = []
                level = len(match.group(1))
                title = _strip_md(match.group(2))
                heading_stack = {k: v for k, v in heading_stack.items() if k < level}
                heading_stack[level] = title
                current_label = " > ".join(heading_stack[k] for k in sorted(heading_stack))
            buf.append(ln)

        if any(not x.is_blank for x in buf):
            sections.append((current_label, buf))

        chunks: list[Chunk] = []
        for label, lines in sections:
            annotated = annotate_tables(lines)
            sample_pages = _extract_pages(annotated)
            sample_header = _format_header(meta.title, label, _format_page_range(sample_pages))
            groups = self._make_splitter(sample_header).split(annotated)
            for idx, group in enumerate(groups, start=1):
                pages = _extract_pages(group)
                header = _format_header(meta.title, label, _format_page_range(pages))
                body = "\n".join(ln.text for ln in group).strip()
                if not body:
                    continue
                extra: dict[str, MetadataValue] = {
                    "section": label,
                    "page_start": min(pages) if pages else 0,
                    "page_end": max(pages) if pages else 0,
                    "part": idx,
                    "total_parts": len(groups),
                }
                chunks.append(Chunk(text=f"{header}\n{body}", chunk_type="section", extra=extra))
        return chunks


# ---------------------------------------------------------------------------
# ChunkerFactory
# ---------------------------------------------------------------------------
class ChunkerFactory:
    """Factory chọn chunker phù hợp dựa trên ``doc_type`` và cấu trúc nội dung.

    Có thể mở rộng khi crawl thêm loại tài liệu mới bằng ``ChunkerFactory.register(...)``.
    """

    _registry: ClassVar[dict[str, type[BaseChunker]]] = {
        "ctdt": CTDTChunker,
        "quy_che": QuyCheChunker,
        "thong_bao": GeneralMarkdownChunker,
    }
    _fallback: ClassVar[type[BaseChunker]] = GeneralMarkdownChunker

    @classmethod
    def register(cls, doc_type: str, chunker_cls: type[BaseChunker]) -> None:
        """Đăng ký chunker cho loại tài liệu mới."""
        cls._registry[doc_type] = chunker_cls

    @classmethod
    def get_chunker(cls, doc: SourceDocument, meta: DocumentMetadata) -> BaseChunker:
        """Trả về instance ``BaseChunker`` phù hợp nhất cho tài liệu."""
        chunker_cls = cls._registry.get(meta.doc_type, cls._fallback)

        # Kiểm tra cấu trúc thực tế để fallback an toàn nếu file không khớp mẫu
        if chunker_cls is QuyCheChunker and not re.search(r"(?m)^\W*Điều\s+\d+", doc.text):
            logger.info("File '%s' không có cấu trúc Điều -> dùng GeneralMarkdownChunker.", doc.source_file)
            return GeneralMarkdownChunker()

        return chunker_cls()

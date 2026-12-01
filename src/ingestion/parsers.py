"""Tầng Parse tài liệu thống nhất: DOCX + Smart PDF (Text local 0 API / Batch OCR có checkpoint).

Thiết kế an toàn quota:
    * File ``.docx`` -> chuyển sang Markdown chuẩn, giữ nguyên logic xử lý bảng gộp ô.
    * File ``.pdf`` -> tự phân loại từng trang bằng PyMuPDF:
        - Trang PDF Text (có đủ chữ tiếng Việt hợp lệ) -> trích xuất trực tiếp local (0 API).
        - Trang PDF Scan (ảnh) -> gửi Batch OCR (4 trang/request) qua Gemini với fallback
          model và lưu cache từng trang vào ``.cache/<stem>/page_XXX.md``.
    * Hỗ trợ ``max_ocr_files`` để kiểm soát quota từng đợt; file ``.doc`` cũ ghi log rõ,
      không làm crash pipeline.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf
from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from google import genai
from google.genai import types

from src import config

logger = logging.getLogger(__name__)

_BATCH_OCR_SIZE = 4
_TEXT_PAGE_MIN_CHARS = 120

_BATCH_OCR_PROMPT = """Bạn là hệ thống OCR chuyên xử lý văn bản quy chế giáo dục và chương trình đào tạo tiếng Việt.
Dưới đây là nhiều trang ảnh liên tiếp của cùng một tài liệu. Hãy trích xuất TOÀN BỘ nội dung chữ của TỪNG TRANG sang định dạng Markdown sạch:
1. Bắt buộc mở đầu mỗi trang bằng đúng thẻ đánh dấu: <!-- TRANG X --> (với X là số trang tương ứng được ghi ngay phía trên mỗi ảnh).
2. Giữ nguyên văn từng chữ, con số, mã hiệu; không tóm tắt, không tự ý bỏ sót hay thêm nội dung.
3. Dùng tiêu đề Markdown (#, ##, ###) cho các phần như Chương, Mục, Điều.
4. Nếu có bảng biểu, hãy kẻ lại đầy đủ bằng bảng Markdown.
5. Bỏ qua các chi tiết trang trí không cần thiết như logo, con dấu đỏ chèn lên chữ, số trang ở góc giấy.
Chỉ trả về nội dung Markdown thuần, không thêm lời giải thích mở đầu hay kết thúc."""


# ---------------------------------------------------------------------- models
@dataclass
class PdfClassification:
    total_pages: int
    text_pages: list[int] = field(default_factory=list)  # 0-based indices
    scan_pages: list[int] = field(default_factory=list)  # 0-based indices

    @property
    def kind(self) -> str:
        if not self.scan_pages:
            return "pdf_text"
        if not self.text_pages:
            return "pdf_scan"
        return "pdf_hybrid"


@dataclass
class ParseFileResult:
    raw_path: str
    output_md_path: str
    kind: str  # "docx" | "pdf_text" | "pdf_scan" | "pdf_hybrid" | "unsupported_doc"
    status: str  # "parsed" | "skipped_exists" | "pending_ocr" | "unsupported" | "failed"
    pages: int = 0
    ocr_pages: int = 0
    error: str = ""


@dataclass
class ParseBatchReport:
    results: list[ParseFileResult] = field(default_factory=list)

    def pending_ocr_files(self) -> list[ParseFileResult]:
        return [r for r in self.results if r.status == "pending_ocr"]


# ----------------------------------------------------------------- DOCX parser
def _iter_block_items(parent: Any):
    for child in parent.element.body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, parent)
        elif isinstance(child, CT_Tbl):
            yield Table(child, parent)


def _table_to_markdown(table: Table) -> str:
    parsed_rows: list[list[str]] = []
    for row in table.rows:
        cells_text: list[str] = []
        prev_tc = None
        for cell in row.cells:
            if cell._tc == prev_tc:
                cells_text.append("")
            else:
                clean_text = " ".join(cell.text.split()).replace("|", "/")
                cells_text.append(clean_text)
                prev_tc = cell._tc
        if any(cells_text):
            parsed_rows.append(cells_text)

    if not parsed_rows:
        return ""

    max_cols = max(len(r) for r in parsed_rows)
    md_lines: list[str] = []
    for i, r in enumerate(parsed_rows):
        padded = r + [""] * (max_cols - len(r))
        md_lines.append("| " + " | ".join(padded) + " |")
        if i == 0:
            md_lines.append("| " + " | ".join(["---"] * max_cols) + " |")
    return "\n".join(md_lines)


def parse_docx_to_md(input_path: Path, output_path: Path) -> None:
    """Chuyển đổi file ``.docx`` sang Markdown sạch, bảo toàn cấu trúc bảng gộp ô."""
    doc = Document(str(input_path))
    blocks: list[str] = []
    for block in _iter_block_items(doc):
        if isinstance(block, Paragraph):
            text = " ".join(block.text.split())
            if text:
                blocks.append(text)
        elif isinstance(block, Table):
            md_table = _table_to_markdown(block)
            if md_table:
                blocks.append(md_table)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n\n".join(blocks), encoding="utf-8")


# ------------------------------------------------------------- Smart PDF parser
def _is_valid_text_page(text: str) -> bool:
    stripped = re.sub(r"\s+", "", text or "")
    if len(stripped) < _TEXT_PAGE_MIN_CHARS:
        return False
    # Kiểm tra lỗi font (nhiều ký tự thay thế \ufffd hoặc ký tự điều khiển lạ)
    bad_chars = stripped.count("\ufffd") + sum(1 for ch in stripped if ord(ch) < 32)
    if bad_chars / max(1, len(stripped)) > 0.05:
        return False
    alnum = sum(1 for ch in stripped if ch.isalnum())
    return (alnum / max(1, len(stripped))) >= 0.55


def classify_pdf(pdf_path: Path) -> PdfClassification:
    """Phân loại từng trang của file PDF là Text local hay ảnh Scan cần OCR."""
    text_pages: list[int] = []
    scan_pages: list[int] = []
    with pymupdf.open(str(pdf_path)) as doc:
        total = len(doc)
        for idx in range(total):
            page_text = doc[idx].get_text("text") or ""
            if _is_valid_text_page(page_text):
                text_pages.append(idx)
            else:
                scan_pages.append(idx)
    return PdfClassification(total_pages=total, text_pages=text_pages, scan_pages=scan_pages)


class GeminiBatchOCR:
    """Batch OCR qua Google GenAI SDK với xoay vòng model dự phòng."""

    def __init__(self, models: tuple[str, ...] = config.LLM_FALLBACK_MODELS) -> None:
        api_key = os.getenv(config.GEMINI_API_KEY_ENV)
        if not api_key:
            raise ValueError(f"Chưa tìm thấy {config.GEMINI_API_KEY_ENV} trong file .env.")
        self._client = genai.Client(api_key=api_key)
        self._models = list(models)
        self._disabled: set[str] = set()
        self._idx = 0

    def ocr_batch(self, contents: list[Any], page_nums: list[int]) -> str:
        pages_label = f"trang {page_nums[0]}-{page_nums[-1]}" if len(page_nums) > 1 else f"trang {page_nums[0]}"

        for round_idx in range(2):
            active = [m for m in self._models if m not in self._disabled]
            if not active:
                break
            tried = 0
            while tried < len(active):
                model_name = active[self._idx % len(active)]
                try:
                    resp = self._client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=types.GenerateContentConfig(temperature=0.0),
                    )
                    text = (resp.text or "").strip()
                    if text:
                        logger.info("OCR %s thành công (%s).", pages_label, model_name)
                        return text
                except Exception as exc:
                    msg = str(exc).lower()
                    if any(code in msg for code in ("401", "403")):
                        raise
                    if "404" in msg or "not_found" in msg:
                        self._disabled.add(model_name)
                    else:
                        logger.warning("OCR %s lỗi ở %s -> đổi model kế tiếp.", pages_label, model_name)
                    self._idx += 1
                    tried += 1
                    time.sleep(1.5)

            if round_idx == 0:
                logger.warning("Tất cả model đều bận ở %s, đợi 35s rồi thử lại...", pages_label)
                time.sleep(35)

        raise RuntimeError(f"Không thể OCR {pages_label} sau khi thử danh sách model fallback.")


def _split_ocr_batch_output(raw_text: str, page_nums: list[int]) -> dict[int, str]:
    pattern = re.compile(r"<!--\s*TRANG\s*(\d+)\s*-->")
    matches = list(pattern.finditer(raw_text))
    parsed: dict[int, str] = {}
    for i, m in enumerate(matches):
        p_num = int(m.group(1))
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(raw_text)
        parsed[p_num] = raw_text[start:end].strip()

    if all(p in parsed and parsed[p] for p in page_nums):
        return parsed

    fallback = {page_nums[0]: raw_text.strip()}
    for p in page_nums[1:]:
        fallback[p] = ""
    return fallback


def parse_pdf_smart(
    pdf_path: Path,
    output_path: Path,
    *,
    allow_ocr: bool = True,
    ocr_engine: GeminiBatchOCR | None = None,
) -> ParseFileResult:
    """Parse PDF thông minh: trang Text đọc local 0 API, chỉ trang Scan mới gọi Batch OCR."""
    cls = classify_pdf(pdf_path)
    rel_raw = pdf_path.relative_to(config.PROJECT_ROOT).as_posix()
    rel_out = output_path.relative_to(config.PROJECT_ROOT).as_posix()

    cache_dir = output_path.parent / ".cache" / pdf_path.stem
    missing_scan_pages = [
        idx for idx in cls.scan_pages if not (cache_dir / f"page_{idx + 1:03d}.md").exists()
    ]

    if missing_scan_pages and not allow_ocr:
        return ParseFileResult(
            raw_path=rel_raw,
            output_md_path=rel_out,
            kind=cls.kind,
            status="pending_ocr",
            pages=cls.total_pages,
            ocr_pages=len(missing_scan_pages),
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if cls.scan_pages:
        cache_dir.mkdir(parents=True, exist_ok=True)

    page_texts: dict[int, str] = {}
    with pymupdf.open(str(pdf_path)) as doc:
        # 1. Trích xuất local toàn bộ trang PDF Text (0 lần gọi API)
        for idx in cls.text_pages:
            raw_txt = (doc[idx].get_text("text") or "").strip()
            page_texts[idx + 1] = raw_txt

        # 2. Đọc cache cho các trang Scan đã có sẵn
        for idx in cls.scan_pages:
            p_num = idx + 1
            c_file = cache_dir / f"page_{p_num:03d}.md"
            if c_file.exists():
                page_texts[p_num] = c_file.read_text(encoding="utf-8").strip()

        # 3. Chỉ gọi Batch OCR cho các trang Scan còn thiếu
        if missing_scan_pages:
            ocr = ocr_engine or GeminiBatchOCR()
            for i in range(0, len(missing_scan_pages), _BATCH_OCR_SIZE):
                batch_indices = missing_scan_pages[i : i + _BATCH_OCR_SIZE]
                page_nums = [idx + 1 for idx in batch_indices]
                logger.info(
                    "OCR '%s': nhóm trang %s / %d...",
                    pdf_path.name,
                    page_nums,
                    cls.total_pages,
                )
                contents: list[Any] = [_BATCH_OCR_PROMPT]
                for idx in batch_indices:
                    pix = doc[idx].get_pixmap(matrix=pymupdf.Matrix(2, 2))
                    contents.append(f"--- ẢNH TRANG {idx + 1} ---")
                    contents.append(types.Part.from_bytes(data=pix.tobytes("png"), mime_type="image/png"))

                raw_batch = ocr.ocr_batch(contents, page_nums)
                split_pages = _split_ocr_batch_output(raw_batch, page_nums)
                for p_num, p_text in split_pages.items():
                    (cache_dir / f"page_{p_num:03d}.md").write_text(p_text, encoding="utf-8")
                    page_texts[p_num] = p_text
                if i + _BATCH_OCR_SIZE < len(missing_scan_pages):
                    time.sleep(3.0)

    all_pages_md: list[str] = []
    for p_num in range(1, cls.total_pages + 1):
        txt = (page_texts.get(p_num) or "").strip()
        if txt:
            all_pages_md.append(f"<!-- TRANG {p_num} -->\n\n{txt}")

    output_path.write_text("\n\n---\n\n".join(all_pages_md), encoding="utf-8")
    return ParseFileResult(
        raw_path=rel_raw,
        output_md_path=rel_out,
        kind=cls.kind,
        status="parsed",
        pages=cls.total_pages,
        ocr_pages=len(missing_scan_pages),
    )


# ------------------------------------------------------------------ Dispatcher
class DocumentParserDispatcher:
    """Điều phối parse toàn bộ file trong ``data/raw/`` sang ``data/processed/``."""

    def __init__(
        self,
        raw_dir: Path = config.RAW_DIR,
        processed_dir: Path = config.PROCESSED_DIR,
    ) -> None:
        self.raw_dir = Path(raw_dir)
        self.processed_dir = Path(processed_dir)

    def parse_all(
        self,
        *,
        max_ocr_files: int = 2,
        force: bool = False,
    ) -> ParseBatchReport:
        """Parse 100% file ``.docx`` & PDF Text; giới hạn tối đa ``max_ocr_files`` PDF Scan."""
        report = ParseBatchReport()
        ocr_done_count = 0
        ocr_engine: GeminiBatchOCR | None = None

        raw_files = sorted(
            p
            for p in self.raw_dir.rglob("*")
            if p.is_file() and not p.name.startswith(("~$", "."))
        )

        # Ưu tiên parse .docx và PDF Text trước, rồi mới tới PDF Scan theo số trang tăng dần
        docx_and_doc: list[Path] = []
        pdf_files: list[Path] = []
        for p in raw_files:
            ext = p.suffix.lower()
            if ext in (".docx", ".doc"):
                docx_and_doc.append(p)
            elif ext == ".pdf":
                pdf_files.append(p)

        for p in docx_and_doc:
            rel_sub = p.relative_to(self.raw_dir)
            out_path = self.processed_dir / rel_sub.with_suffix(".md")
            rel_raw = p.relative_to(config.PROJECT_ROOT).as_posix()
            rel_out = out_path.relative_to(config.PROJECT_ROOT).as_posix()

            if p.suffix.lower() == ".doc":
                logger.warning("[Bỏ qua .doc cũ] %s — cần chuyển sang .docx thủ công.", rel_raw)
                report.results.append(
                    ParseFileResult(
                        raw_path=rel_raw,
                        output_md_path=rel_out,
                        kind="unsupported_doc",
                        status="unsupported",
                        error="Định dạng .doc cũ không đọc trực tiếp được bằng python-docx",
                    )
                )
                continue

            if out_path.exists() and not force:
                report.results.append(
                    ParseFileResult(
                        raw_path=rel_raw,
                        output_md_path=rel_out,
                        kind="docx",
                        status="skipped_exists",
                    )
                )
                continue

            try:
                parse_docx_to_md(p, out_path)
                logger.info("[DOCX OK] %s -> %s", p.name, out_path.name)
                report.results.append(
                    ParseFileResult(
                        raw_path=rel_raw,
                        output_md_path=rel_out,
                        kind="docx",
                        status="parsed",
                    )
                )
            except Exception as exc:
                logger.error("[DOCX LỖI] %s: %s", p.name, exc)
                report.results.append(
                    ParseFileResult(
                        raw_path=rel_raw,
                        output_md_path=rel_out,
                        kind="docx",
                        status="failed",
                        error=str(exc),
                    )
                )

        # Phân loại các file PDF để xử lý toàn bộ PDF Text trước, sau đó PDF Scan (ưu tiên file ngắn trước)
        pdf_entries: list[tuple[Path, Path, PdfClassification | None]] = []
        for p in pdf_files:
            rel_sub = p.relative_to(self.raw_dir)
            out_path = self.processed_dir / rel_sub.with_suffix(".md")
            if out_path.exists() and not force:
                report.results.append(
                    ParseFileResult(
                        raw_path=p.relative_to(config.PROJECT_ROOT).as_posix(),
                        output_md_path=out_path.relative_to(config.PROJECT_ROOT).as_posix(),
                        kind="pdf_cached",
                        status="skipped_exists",
                    )
                )
                continue
            try:
                cls = classify_pdf(p)
                pdf_entries.append((p, out_path, cls))
            except Exception as exc:
                logger.error("[PDF LỖI ĐỌC] %s: %s", p.name, exc)
                report.results.append(
                    ParseFileResult(
                        raw_path=p.relative_to(config.PROJECT_ROOT).as_posix(),
                        output_md_path=out_path.relative_to(config.PROJECT_ROOT).as_posix(),
                        kind="pdf_error",
                        status="failed",
                        error=str(exc),
                    )
                )

        # Sắp xếp: PDF Text trước (len(scan_pages)==0), rồi đến PDF Scan ít trang trước
        pdf_entries.sort(key=lambda item: (len(item[2].scan_pages) if item[2] else 9999, item[0].name))

        for p, out_path, cls in pdf_entries:
            assert cls is not None
            needs_ocr = len(cls.scan_pages) > 0
            allow_ocr = (not needs_ocr) or (max_ocr_files < 0) or (ocr_done_count < max_ocr_files)

            try:
                if needs_ocr and allow_ocr and ocr_engine is None:
                    ocr_engine = GeminiBatchOCR()
                res = parse_pdf_smart(
                    p,
                    out_path,
                    allow_ocr=allow_ocr,
                    ocr_engine=ocr_engine,
                )
                if needs_ocr and res.status == "parsed" and res.ocr_pages > 0:
                    ocr_done_count += 1
                report.results.append(res)
                logger.info(
                    "[PDF %s] %s (%s, %d trang, ocr=%d)",
                    res.status.upper(),
                    p.name,
                    res.kind,
                    res.pages,
                    res.ocr_pages,
                )
            except Exception as exc:
                logger.error("[PDF LỖI PARSE] %s: %s", p.name, exc)
                report.results.append(
                    ParseFileResult(
                        raw_path=p.relative_to(config.PROJECT_ROOT).as_posix(),
                        output_md_path=out_path.relative_to(config.PROJECT_ROOT).as_posix(),
                        kind=cls.kind,
                        status="failed",
                        pages=cls.total_pages,
                        error=str(exc),
                    )
                )

        return report

"""DocumentSummarizer: Tóm tắt toàn văn tài liệu từ ``data/processed/`` qua ``metadata_catalog.json``.

Không dùng Vector Search Top-K để tóm tắt. Hỗ trợ 2 chiến lược tự động:
    * **Direct (1 lượt)** khi văn bản ngắn hơn ``config.SUMMARY_DIRECT_MAX_CHARS``.
    * **Map-Reduce** khi văn bản dài vượt ngưỡng (sẵn sàng cho văn bản crawl dài sau này).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from src import config
from src.ingestion.metadata import MetadataCatalog
from src.rag.llm_client import GeminiLLMClient
from src.rag.models import Citation, RAGResponse
from src.rag.prompts import (
    build_map_system_prompt,
    build_reduce_user_prompt,
    build_summary_system_prompt,
    build_summary_user_prompt,
)

logger = logging.getLogger(__name__)


def _fold_text(text: str) -> str:
    """Chuẩn hóa chữ thường và bỏ dấu tiếng Việt để so khớp tên tài liệu/ngành linh hoạt."""
    s = unicodedata.normalize("NFD", text.lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.replace("đ", "d")
    return re.sub(r"\s+", " ", s).strip()


def _tokenize_folded(text: str) -> set[str]:
    return set(re.findall(r"[0-9a-z]+", _fold_text(text)))


def _make_acronym(phrase: str) -> str:
    """Tạo viết tắt từ chữ cái đầu (vd: 'Trí tuệ nhân tạo' -> 'ttnt')."""
    words = re.findall(r"[a-z]+", _fold_text(phrase))
    return "".join(w[0] for w in words) if len(words) >= 2 else ""


class DocumentSummarizer:
    """Đọc động danh mục từ ``data/metadata_catalog.json`` và tóm tắt file Markdown sạch."""

    def __init__(
        self,
        llm_client: GeminiLLMClient,
        catalog_path: Path = config.METADATA_CATALOG_PATH,
        processed_dir: Path = config.PROCESSED_DIR,
        direct_max_chars: int = config.SUMMARY_DIRECT_MAX_CHARS,
        map_chunk_chars: int = config.SUMMARY_MAP_CHUNK_CHARS,
        map_overlap_chars: int = config.SUMMARY_MAP_OVERLAP_CHARS,
    ) -> None:
        self.llm = llm_client
        self.catalog_path = Path(catalog_path)
        self.processed_dir = Path(processed_dir)
        self.direct_max_chars = direct_max_chars
        self.map_chunk_chars = map_chunk_chars
        self.map_overlap_chars = map_overlap_chars
        self._catalog = MetadataCatalog(self.catalog_path)

    # ------------------------------------------------------------------ catalog
    def refresh_catalog(self) -> None:
        """Nạp lại ``metadata_catalog.json`` (dùng khi vừa ingest tài liệu mới)."""
        self._catalog = MetadataCatalog(self.catalog_path)

    def list_documents(self) -> list[dict[str, Any]]:
        """Trả về danh sách metadata của toàn bộ tài liệu đang có trong catalog."""
        docs: list[dict[str, Any]] = []
        for source_file, entry in self._catalog.documents.items():
            docs.append(
                {
                    "source_file": entry.get("source_file", source_file),
                    "source_path": entry.get("source_path", source_file),
                    "doc_type": entry.get("doc_type", ""),
                    "title": entry.get("title", source_file),
                    "major": entry.get("major", ""),
                    "degree_level": entry.get("degree_level", ""),
                    "year": entry.get("year", ""),
                    "year_type": entry.get("year_type", ""),
                    "doc_number": entry.get("doc_number", ""),
                    "major_code": entry.get("major_code", ""),
                    "source_url": entry.get("source_url", ""),
                    "chunk_count": entry.get("chunk_count", 0),
                }
            )
        return docs

    def find_document(self, query_or_target: str) -> dict[str, Any] | None:
        """Tìm tài liệu phù hợp nhất trong catalog theo tên file, ngành học, tiêu đề hoặc số hiệu."""
        raw = query_or_target.strip()
        if not raw:
            return None

        docs = self.list_documents()
        if not docs:
            return None

        folded_q = _fold_text(raw)
        q_tokens = _tokenize_folded(raw)

        # 1. Khớp chính xác source_file hoặc source_path
        for doc in docs:
            if raw.lower() in (doc["source_file"].lower(), doc["source_path"].lower()):
                return doc

        # 2. Chấm điểm động dựa trên metadata của từng tài liệu trong catalog
        best_doc: dict[str, Any] | None = None
        best_score = 0.0

        for doc in docs:
            score = 0.0
            major = doc.get("major", "")
            title = doc.get("title", "")
            doc_number = doc.get("doc_number", "")
            stem = Path(doc["source_file"]).stem

            folded_major = _fold_text(major)
            folded_title = _fold_text(title)
            folded_stem = _fold_text(stem.replace("_", " "))
            folded_doc_num = _fold_text(doc_number)

            # Khớp trực tiếp tên ngành (không tính "Chung")
            if folded_major and folded_major != "chung":
                if folded_major in folded_q:
                    score += 10.0
                acronym = _make_acronym(major)
                if acronym and acronym in q_tokens:
                    score += 6.0

            # Khớp số hiệu văn bản (vd: 1130, 228)
            if folded_doc_num:
                num_prefix = folded_doc_num.split("/")[0]
                if folded_doc_num in folded_q:
                    score += 10.0
                elif num_prefix and len(num_prefix) >= 2 and num_prefix in q_tokens:
                    score += 5.0

            # Khớp tiêu đề hoặc tên file
            if folded_title and folded_title in folded_q:
                score += 10.0
            if folded_stem and folded_stem in folded_q:
                score += 8.0

            # Độ trùng lặp token trên tiêu đề + ngành + tên file (bỏ từ dừng phổ biến)
            stopwords = {
                "tom", "tat", "tong", "quan", "gioi", "thieu", "nganh", "tai", "vku",
                "cho", "hoc", "sinh", "lop", "12", "dang", "tim", "hieu", "nguyen", "vong",
                "nhung", "quan", "trong", "nhat", "can", "nho", "trong", "ve", "cua", "va",
                "cac", "la", "gi", "hay", "giup", "toi", "minh", "em", "bo", "van", "ban",
            }
            doc_tokens = (_tokenize_folded(f"{title} {major} {stem}") - stopwords)
            meaningful_q_tokens = q_tokens - stopwords
            overlap = meaningful_q_tokens & doc_tokens
            if overlap:
                # Ưu tiên token đặc thù (vd: 'ai', 'it', 'thi', 'ngoai', 'ngu', 'ket', 'thuc')
                score += len(overlap) * 1.8 + (len(overlap) / max(1, len(doc_tokens))) * 3.0

            # Khớp năm nếu người dùng có nhắc tới năm
            year = str(doc.get("year", "")).strip()
            if year and year in q_tokens:
                score += 1.5

            # Ưu tiên đúng doc_type nếu câu hỏi có từ khóa rõ loại tài liệu
            if doc.get("doc_type") == "ctdt" and any(k in folded_q for k in ("nganh", "chuong trinh dao tao", "ctdt")):
                score += 1.5
            if doc.get("doc_type") == "quy_che" and any(k in folded_q for k in ("quy dinh", "quy che", "quyet dinh")):
                score += 1.5

            if score > best_score:
                best_score = score
                best_doc = doc

        # Ngưỡng tối thiểu để tránh khớp nhầm khi người dùng hỏi tài liệu không tồn tại
        return best_doc if best_score >= 3.5 else None

    # ---------------------------------------------------------------- summarize
    def summarize(
        self,
        target: str,
        audience: str = "sinh_vien",
        user_request: str = "",
        temperature: float = config.SUMMARY_TEMPERATURE,
    ) -> RAGResponse:
        """Tóm tắt toàn văn một tài liệu (tự động chọn Direct hoặc Map-Reduce)."""
        doc_meta, content = self._load_target_document(target)
        citation = self._build_doc_citation(doc_meta)
        sys_prompt = build_summary_system_prompt(doc_meta.get("doc_type", ""), audience)

        if len(content) <= self.direct_max_chars:
            strategy = "direct"
            user_prompt = build_summary_user_prompt(doc_meta, content, user_request)
            answer, model_used = self.llm.generate(sys_prompt, user_prompt, temperature=temperature)
        else:
            strategy = "map_reduce"
            answer, model_used = self._summarize_map_reduce(
                doc_meta=doc_meta,
                content=content,
                sys_prompt=sys_prompt,
                user_request=user_request,
                temperature=temperature,
            )

        return RAGResponse(
            answer=answer,
            mode="summary",
            citations=[citation],
            retrieved_chunks=[],
            model_used=model_used,
            audience=audience,
            query=user_request or target,
            metadata={
                "strategy": strategy,
                "source_file": doc_meta["source_file"],
                "doc_chars": len(content),
            },
        )

    def summarize_stream(
        self,
        target: str,
        audience: str = "sinh_vien",
        user_request: str = "",
        temperature: float = config.SUMMARY_TEMPERATURE,
    ) -> tuple[dict[str, Any], Iterator[str]]:
        """Tóm tắt dạng streaming: trả về ``(meta_info, token_iterator)``."""
        doc_meta, content = self._load_target_document(target)
        citation = self._build_doc_citation(doc_meta)
        sys_prompt = build_summary_system_prompt(doc_meta.get("doc_type", ""), audience)

        if len(content) <= self.direct_max_chars:
            strategy = "direct"
            user_prompt = build_summary_user_prompt(doc_meta, content, user_request)
            stream = self.llm.generate_stream(sys_prompt, user_prompt, temperature=temperature)
        else:
            strategy = "map_reduce"
            parts = self._split_for_map(content)
            map_sys = build_map_system_prompt()
            partials: list[str] = []
            for idx, part in enumerate(parts, start=1):
                logger.info("Map-Reduce tóm tắt phần %d/%d của '%s'...", idx, len(parts), doc_meta["source_file"])
                p_sum, _ = self.llm.generate(map_sys, part, temperature=temperature)
                partials.append(p_sum)
            reduce_prompt = build_reduce_user_prompt(doc_meta, partials, user_request)
            stream = self.llm.generate_stream(sys_prompt, reduce_prompt, temperature=temperature)

        meta_info: dict[str, Any] = {
            "mode": "summary",
            "audience": audience,
            "citations": [citation],
            "retrieved_chunks": [],
            "strategy": strategy,
            "source_file": doc_meta["source_file"],
            "doc_chars": len(content),
        }
        return meta_info, stream

    # ---------------------------------------------------------------- internal
    def _load_target_document(self, target: str) -> tuple[dict[str, Any], str]:
        doc_meta = self.find_document(target)
        if doc_meta is None:
            available = ", ".join(d["title"] for d in self.list_documents())
            raise FileNotFoundError(
                f"Không tìm thấy tài liệu khớp với '{target}' trong danh mục. "
                f"Các tài liệu hiện có: {available or '(trống)'}"
            )
        file_path = self.processed_dir / doc_meta["source_path"]
        if not file_path.exists():
            raise FileNotFoundError(f"File nguồn không tồn tại trên đĩa: {file_path}")
        content = file_path.read_text(encoding="utf-8")
        return doc_meta, content

    @staticmethod
    def _build_doc_citation(doc_meta: dict[str, Any]) -> Citation:
        year = str(doc_meta.get("year", ""))
        year_type = str(doc_meta.get("year_type", ""))
        loc_parts: list[str] = []
        if doc_meta.get("doc_number"):
            loc_parts.append(f"Số {doc_meta['doc_number']}")
        if year:
            loc_parts.append(f"Khóa {year}" if year_type == "khoa_tuyen_sinh" else f"Năm {year}")
        return Citation(
            source_file=str(doc_meta.get("source_file", "")),
            title=str(doc_meta.get("title", "")),
            doc_type=str(doc_meta.get("doc_type", "")),
            year=year,
            doc_number=str(doc_meta.get("doc_number", "")),
            major=str(doc_meta.get("major", "")),
            location=" | ".join(loc_parts),
            source_url=str(doc_meta.get("source_url", "")),
        )

    def _split_for_map(self, content: str) -> list[str]:
        """Chia văn bản dài thành các phần gần ranh giới đoạn/dòng để chạy Map-Reduce."""
        paragraphs = content.split("\n\n")
        chunks: list[str] = []
        buf: list[str] = []
        buf_len = 0

        for para in paragraphs:
            p_len = len(para) + 2
            if buf and buf_len + p_len > self.map_chunk_chars:
                joined = "\n\n".join(buf)
                chunks.append(joined)
                overlap_text = joined[-self.map_overlap_chars :] if self.map_overlap_chars > 0 else ""
                buf = [overlap_text, para] if overlap_text else [para]
                buf_len = sum(len(x) + 2 for x in buf)
            else:
                buf.append(para)
                buf_len += p_len

        if buf:
            chunks.append("\n\n".join(buf))
        return chunks

    def _summarize_map_reduce(
        self,
        doc_meta: dict[str, Any],
        content: str,
        sys_prompt: str,
        user_request: str,
        temperature: float,
    ) -> tuple[str, str]:
        parts = self._split_for_map(content)
        map_sys = build_map_system_prompt()
        partials: list[str] = []
        for idx, part in enumerate(parts, start=1):
            logger.info("Map-Reduce tóm tắt phần %d/%d của '%s'...", idx, len(parts), doc_meta["source_file"])
            p_sum, _ = self.llm.generate(map_sys, part, temperature=temperature)
            partials.append(p_sum)

        reduce_prompt = build_reduce_user_prompt(doc_meta, partials, user_request)
        return self.llm.generate(sys_prompt, reduce_prompt, temperature=temperature)

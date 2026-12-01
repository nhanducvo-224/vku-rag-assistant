"""Điều phối toàn bộ quy trình Data Ingestion (hỗ trợ nạp tăng tiến và ``--reset``)."""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src import config
from src.ingestion.chunkers import ChunkerFactory
from src.ingestion.course_parser import parse_courses_from_ctdt
from src.ingestion.course_store import CourseStore
from src.ingestion.embedder import GeminiEmbedder
from src.ingestion.loader import DocumentLoader
from src.ingestion.metadata import MetadataCatalog, MetadataExtractor
from src.ingestion.models import DocumentMetadata, MetadataValue
from src.ingestion.vector_store import ChromaVectorStore

logger = logging.getLogger(__name__)


@dataclass
class FileIngestReport:
    """Kết quả nạp cho một file tài liệu."""

    source_file: str
    doc_type: str
    status: str  # "ingested" | "skipped" | "removed"
    chunk_count: int
    course_count: int = 0
    chunker_name: str = ""
    manual_fields: list[str] = field(default_factory=list)


@dataclass
class PipelineReport:
    """Tổng kết một lần chạy ingestion."""

    files: list[FileIngestReport] = field(default_factory=list)
    total_chunks_in_store: int = 0
    total_courses_in_store: int = 0


def _metadata_fingerprint(meta: DocumentMetadata) -> str:
    payload = json.dumps(meta.editable_dict(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _make_chunk_id(source_file: str, chunk_index: int) -> str:
    file_hash = hashlib.sha1(source_file.encode("utf-8")).hexdigest()[:12]
    return f"{file_hash}_{chunk_index:04d}"


class IngestionPipeline:
    """Pipeline nạp dữ liệu từ ``data/processed/`` vào ChromaDB.

    Hỗ trợ:
        * Chế độ mặc định (incremental): chỉ embed các file mới, file đổi nội dung,
          file đổi metadata thủ công trong ``metadata_catalog.json`` hoặc khi
          ``CHUNKER_VERSION`` thay đổi. Tự dọn chunk của file đã bị xóa khỏi thư mục.
        * Chế độ ``reset=True``: xóa toàn bộ collection và dựng lại từ đầu.
    """

    def __init__(
        self,
        loader: DocumentLoader | None = None,
        extractor: MetadataExtractor | None = None,
        catalog: MetadataCatalog | None = None,
        embedder: GeminiEmbedder | None = None,
        vector_store: ChromaVectorStore | None = None,
        course_store: CourseStore | None = None,
    ) -> None:
        self.loader = loader or DocumentLoader()
        self.extractor = extractor or MetadataExtractor()
        self.catalog = catalog or MetadataCatalog()
        self.embedder = embedder or GeminiEmbedder()
        self.vector_store = vector_store or ChromaVectorStore()
        self.course_store = course_store or CourseStore()

    def run(self, reset: bool = False, max_files: int | None = None) -> PipelineReport:
        """Chạy pipeline nạp dữ liệu (lưu checkpoint sau từng file, hỗ trợ ``max_files``)."""
        report = PipelineReport()

        if reset:
            logger.info("Chế độ --reset: xóa toàn bộ vector store và courses.db để nạp lại từ đầu.")
            self.vector_store.reset_collection()
            self.course_store.reset()

        docs = list(self.loader.iter_documents())
        discovered_files = {d.source_file for d in docs}

        # Dọn các file đã bị xóa khỏi data/processed/
        if not reset:
            stale_sources = self.vector_store.list_sources() - discovered_files
            for stale in sorted(stale_sources):
                removed = self.vector_store.delete_by_source(stale)
                self.course_store.delete_by_source(stale)
                self.catalog.remove(stale)
                report.files.append(
                    FileIngestReport(
                        source_file=stale,
                        doc_type="",
                        status="removed",
                        chunk_count=removed,
                    )
                )

        # Sắp xếp ưu tiên: đại diện mới nhất của từng ngành trước (2026/2025/2024), rồi các file còn lại
        prepared = []
        for doc in docs:
            auto_meta = self.extractor.extract(doc)
            meta, manual_fields = self.catalog.resolve(auto_meta)
            meta_fp = _metadata_fingerprint(meta)
            prepared.append((doc, meta, manual_fields, meta_fp))

        if max_files is not None and max_files > 0:
            # Ưu tiên đưa 1 file mới nhất của mỗi ngành chưa nạp lên đầu
            seen_majors: set[str] = set()
            priority_list = []
            rest_list = []
            for item in sorted(
                prepared,
                key=lambda x: (-(int(x[1].year) if x[1].year.isdigit() else 0), x[0].source_file),
            ):
                doc, meta, _mf, meta_fp = item
                already = (not reset) and self._is_up_to_date(doc.source_file, doc.content_hash, meta_fp)
                if not already and meta.major and meta.major not in seen_majors:
                    seen_majors.add(meta.major)
                    priority_list.append(item)
                else:
                    rest_list.append(item)
            prepared = priority_list + rest_list

        ingested_now = 0
        # Xử lý từng file tìm được
        for doc, meta, manual_fields, meta_fp in prepared:
            if not reset and self._is_up_to_date(doc.source_file, doc.content_hash, meta_fp):
                existing_count = self.vector_store.count_by_source(doc.source_file)
                course_count = self.course_store.count_by_source(doc.source_file)
                # Nếu là CTĐT nhưng courses.db chưa có dữ liệu -> tự động đồng bộ luôn
                if meta.doc_type == "ctdt" and course_count == 0:
                    parsed_courses = parse_courses_from_ctdt(doc, meta)
                    course_count = self.course_store.upsert_courses(doc.source_file, parsed_courses)
                logger.info(
                    "[Bỏ qua - không đổi] %s (%d chunks, %d học phần)",
                    doc.source_file,
                    existing_count,
                    course_count,
                )
                report.files.append(
                    FileIngestReport(
                        source_file=doc.source_file,
                        doc_type=meta.doc_type,
                        status="skipped",
                        chunk_count=existing_count,
                        course_count=course_count,
                        manual_fields=manual_fields,
                    )
                )
                continue

            if max_files is not None and max_files > 0 and ingested_now >= max_files:
                continue

            chunker = ChunkerFactory.get_chunker(doc, meta)
            chunks = chunker.chunk(doc, meta)
            logger.info(
                "[Đang nạp] %s | type=%s | chunker=%s | %d chunks",
                doc.source_file,
                meta.doc_type,
                chunker.__class__.__name__,
                len(chunks),
            )

            texts = [c.text for c in chunks]
            embeddings = self.embedder.embed_documents(texts)

            ids: list[str] = []
            metadatas: list[dict[str, MetadataValue]] = []
            base_meta: dict[str, Any] = meta.to_dict()
            for idx, chunk in enumerate(chunks):
                ids.append(_make_chunk_id(doc.source_file, idx))
                chunk_meta: dict[str, MetadataValue] = {
                    **base_meta,
                    "chunk_index": idx,
                    "chunk_type": chunk.chunk_type,
                    "char_count": chunk.char_count,
                    **chunk.extra,
                }
                metadatas.append(chunk_meta)

            if not reset:
                self.vector_store.delete_by_source(doc.source_file)
            self.vector_store.upsert_chunks(
                ids=ids,
                documents=texts,
                embeddings=embeddings,
                metadatas=metadatas,
            )

            # Đồng bộ bảng học phần vào data/courses.db nếu là CTĐT
            course_count = 0
            if meta.doc_type == "ctdt":
                parsed_courses = parse_courses_from_ctdt(doc, meta)
                course_count = self.course_store.upsert_courses(doc.source_file, parsed_courses)
            elif not reset:
                self.course_store.delete_by_source(doc.source_file)

            self.catalog.update_stats(
                doc.source_file,
                content_hash=doc.content_hash,
                metadata_fingerprint=meta_fp,
                chunker_version=config.CHUNKER_VERSION,
                chunk_count=len(chunks),
                ingested_at=datetime.now().isoformat(timespec="seconds"),
            )
            # Lưu checkpoint ngay sau từng file để không bao giờ mất công embed
            self.catalog.save()
            ingested_now += 1
            report.files.append(
                FileIngestReport(
                    source_file=doc.source_file,
                    doc_type=meta.doc_type,
                    status="ingested",
                    chunk_count=len(chunks),
                    course_count=course_count,
                    chunker_name=chunker.__class__.__name__,
                    manual_fields=manual_fields,
                )
            )

        self.catalog.save()
        report.total_chunks_in_store = self.vector_store.count()
        report.total_courses_in_store = self.course_store.count()
        return report

    def _is_up_to_date(self, source_file: str, content_hash: str, meta_fp: str) -> bool:
        entry = self.catalog.documents.get(source_file)
        if not entry:
            return False
        if entry.get("content_hash") != content_hash:
            return False
        if entry.get("metadata_fingerprint") != meta_fp:
            return False
        if entry.get("chunker_version") != config.CHUNKER_VERSION:
            return False
        return self.vector_store.count_by_source(source_file) > 0

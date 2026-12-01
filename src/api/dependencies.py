"""Quản lý vòng đời singleton ``VKURAGEngine`` cho FastAPI."""

from __future__ import annotations

import logging
import threading

from src.rag.engine import VKURAGEngine

logger = logging.getLogger(__name__)

_engine_lock = threading.Lock()
_engine_instance: VKURAGEngine | None = None


def get_engine() -> VKURAGEngine:
    """Trả về singleton ``VKURAGEngine`` (khởi tạo 1 lần duy nhất)."""
    global _engine_instance
    if _engine_instance is None:
        with _engine_lock:
            if _engine_instance is None:
                logger.info("Đang khởi tạo singleton VKURAGEngine...")
                _engine_instance = VKURAGEngine()
                logger.info(
                    "Khởi tạo VKURAGEngine hoàn tất (%d chunks, %d tài liệu).",
                    len(_engine_instance.retriever._corpus_ids),
                    len(_engine_instance.list_documents()),
                )
    return _engine_instance


def reload_engine() -> tuple[int, int]:
    """Làm mới catalog & chỉ mục BM25/ChromaDB mà không cần khởi động lại server.

    Returns:
        ``(total_chunks, total_documents)`` sau khi nạp lại.
    """
    with _engine_lock:
        engine = get_engine() if _engine_instance is None else _engine_instance
        engine.refresh()
        total_chunks = len(engine.retriever._corpus_ids)
        total_docs = len(engine.list_documents())
        logger.info("Đã reload VKURAGEngine (%d chunks, %d tài liệu).", total_chunks, total_docs)
        return total_chunks, total_docs

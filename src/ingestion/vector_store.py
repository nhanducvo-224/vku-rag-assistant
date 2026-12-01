"""Đóng gói thao tác với ChromaDB (PersistentClient, cosine similarity)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import chromadb
from chromadb.api.models.Collection import Collection

from src import config
from src.ingestion.models import MetadataValue

logger = logging.getLogger(__name__)


@dataclass
class SearchResult:
    """Một kết quả truy xuất từ Vector Store."""

    chunk_id: str
    text: str
    score: float
    distance: float
    metadata: dict[str, Any]


class ChromaVectorStore:
    """Quản lý collection ``vku_documents`` trên ``ChromaDB`` cục bộ.

    Args:
        persist_dir: Thư mục lưu DB (mặc định ``config.CHROMA_DIR``).
        collection_name: Tên collection (mặc định ``config.COLLECTION_NAME``).
        distance_metric: Độ đo khoảng cách HNSW (mặc định ``"cosine"``).
    """

    def __init__(
        self,
        persist_dir: Path = config.CHROMA_DIR,
        collection_name: str = config.COLLECTION_NAME,
        distance_metric: str = config.DISTANCE_METRIC,
    ) -> None:
        self.persist_dir = Path(persist_dir)
        self.persist_dir.mkdir(parents=True, exist_ok=True)
        self.collection_name = collection_name
        self.distance_metric = distance_metric

        self._client = chromadb.PersistentClient(path=str(self.persist_dir))
        self._collection = self._get_or_create_collection()

    def _get_or_create_collection(self) -> Collection:
        return self._client.get_or_create_collection(
            name=self.collection_name,
            metadata={"hnsw:space": self.distance_metric},
        )

    # ------------------------------------------------------------------ public
    def reset_collection(self) -> None:
        """Xóa toàn bộ collection và tạo lại từ đầu."""
        try:
            self._client.delete_collection(name=self.collection_name)
            logger.info("Đã xóa collection '%s'.", self.collection_name)
        except Exception:
            # Collection chưa tồn tại
            pass
        self._collection = self._get_or_create_collection()

    def delete_by_source(self, source_file: str) -> int:
        """Xóa toàn bộ chunk thuộc một file nguồn (phục vụ cập nhật tăng tiến)."""
        existing = self._collection.get(where={"source_file": source_file}, include=[])
        ids = existing.get("ids") or []
        if ids:
            self._collection.delete(ids=ids)
            logger.info("Đã xóa %d chunk cũ của '%s'.", len(ids), source_file)
        return len(ids)

    def upsert_chunks(
        self,
        ids: list[str],
        documents: list[str],
        embeddings: list[list[float]],
        metadatas: list[dict[str, MetadataValue]],
    ) -> None:
        """Nạp hoặc ghi đè danh sách chunk vào ChromaDB."""
        if not ids:
            return
        sanitized_meta = [self._sanitize_metadata(m) for m in metadatas]
        self._collection.upsert(
            ids=ids,
            documents=documents,
            embeddings=embeddings,
            metadatas=sanitized_meta,
        )

    def search(
        self,
        query_embedding: list[float],
        top_k: int = config.DEFAULT_TOP_K,
        filters: dict[str, Any] | None = None,
    ) -> list[SearchResult]:
        """Tìm ``top_k`` chunk gần nhất theo cosine similarity.

        Args:
            query_embedding: Vector câu hỏi (tạo bằng ``embed_query``).
            top_k: Số lượng kết quả trả về.
            filters: Điều kiện lọc metadata dạng Chroma ``where`` (tùy chọn).
        """
        total = self._collection.count()
        if total == 0:
            return []

        query_kwargs: dict[str, Any] = {
            "query_embeddings": [query_embedding],
            "n_results": min(top_k, total),
            "include": ["documents", "metadatas", "distances"],
        }
        if filters:
            query_kwargs["where"] = filters

        raw = self._collection.query(**query_kwargs)
        ids = (raw.get("ids") or [[]])[0]
        docs = (raw.get("documents") or [[]])[0]
        metas = (raw.get("metadatas") or [[]])[0]
        dists = (raw.get("distances") or [[]])[0]

        results: list[SearchResult] = []
        for cid, doc, meta, dist in zip(ids, docs, metas, dists):
            score = round(1.0 - float(dist), 4) if self.distance_metric == "cosine" else float(dist)
            results.append(
                SearchResult(
                    chunk_id=cid,
                    text=doc or "",
                    score=score,
                    distance=float(dist),
                    metadata=dict(meta or {}),
                )
            )
        return results

    def count(self) -> int:
        """Tổng số chunk đang lưu trong collection."""
        return self._collection.count()

    def count_by_source(self, source_file: str) -> int:
        """Đếm số chunk của một file nguồn."""
        res = self._collection.get(where={"source_file": source_file}, include=[])
        return len(res.get("ids") or [])

    def list_sources(self) -> set[str]:
        """Trả về tập ``source_file`` hiện có trong collection."""
        res = self._collection.get(include=["metadatas"])
        metas = res.get("metadatas") or []
        return {str(m["source_file"]) for m in metas if m and "source_file" in m}

    def get_chunks_by_source(self, source_file: str, limit: int | None = None) -> list[dict[str, Any]]:
        """Lấy danh sách chunk của một file (hữu ích khi kiểm tra chất lượng cắt đoạn)."""
        res = self._collection.get(
            where={"source_file": source_file},
            include=["documents", "metadatas"],
        )
        items = [
            {"id": cid, "text": doc, "metadata": meta}
            for cid, doc, meta in zip(
                res.get("ids") or [],
                res.get("documents") or [],
                res.get("metadatas") or [],
            )
        ]
        items.sort(key=lambda x: int(x["metadata"].get("chunk_index", 0)))
        return items[:limit] if limit is not None else items

    # ---------------------------------------------------------------- internal
    @staticmethod
    def _sanitize_metadata(meta: dict[str, Any]) -> dict[str, MetadataValue]:
        """ChromaDB chỉ chấp nhận str/int/float/bool (không chấp nhận None)."""
        clean: dict[str, MetadataValue] = {}
        for k, v in meta.items():
            if v is None:
                clean[k] = ""
            elif isinstance(v, (str, int, float, bool)):
                clean[k] = v
            else:
                clean[k] = str(v)
        return clean

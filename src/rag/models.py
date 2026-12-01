"""Các dataclass kết quả chuẩn cho lõi RAG (sẵn sàng serialize JSON cho FastAPI)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

RAGMode = Literal["qa", "summary"]
AudienceType = Literal["sinh_vien", "hoc_sinh_12"]


@dataclass
class RetrievedChunk:
    """Một đoạn văn bản được truy xuất bởi HybridRetriever."""

    chunk_id: str
    text: str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)
    vector_score: float | None = None
    bm25_score: float | None = None
    vector_rank: int | None = None
    bm25_rank: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Citation:
    """Thông tin trích dẫn nguồn chuẩn hóa để hiển thị cho người dùng hoặc trả qua API."""

    source_file: str
    title: str
    doc_type: str = ""
    year: str = ""
    doc_number: str = ""
    major: str = ""
    location: str = ""
    page_range: str = ""
    source_url: str = ""
    label: str = ""

    def __post_init__(self) -> None:
        if not self.label:
            parts: list[str] = [self.title or self.source_file]
            if self.location:
                parts.append(self.location)
            if self.page_range:
                parts.append(self.page_range)
            self.label = "[" + " | ".join(parts) + "]"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RAGResponse:
    """Kết quả trả về thống nhất của VKURAGEngine cho cả chế độ Hỏi đáp và Tóm tắt."""

    answer: str
    mode: RAGMode
    citations: list[Citation] = field(default_factory=list)
    retrieved_chunks: list[RetrievedChunk] = field(default_factory=list)
    model_used: str = ""
    audience: str = "sinh_vien"
    query: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "mode": self.mode,
            "citations": [c.to_dict() for c in self.citations],
            "retrieved_chunks": [c.to_dict() for c in self.retrieved_chunks],
            "model_used": self.model_used,
            "audience": self.audience,
            "query": self.query,
            "metadata": dict(self.metadata),
        }

"""Các cấu trúc dữ liệu dùng chung trong tầng ingestion."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# Kiểu giá trị metadata mà ChromaDB chấp nhận
MetadataValue = str | int | float | bool


@dataclass
class SourceDocument:
    """Một file Markdown đã xử lý (đầu vào của pipeline).

    Attributes:
        path: Đường dẫn tuyệt đối tới file.
        relative_path: Đường dẫn tương đối so với ``PROCESSED_DIR`` (dạng POSIX).
        text: Nội dung file.
        content_hash: SHA-256 của nội dung (phát hiện file thay đổi).
    """

    path: Path
    relative_path: str
    text: str
    content_hash: str

    @property
    def source_file(self) -> str:
        """Tên file gốc - khóa định danh tài liệu trong vector store."""
        return self.path.name


# Các trường metadata "chuẩn" có thể review/chỉnh tay trong catalog JSON
EDITABLE_FIELDS: tuple[str, ...] = (
    "doc_type",
    "title",
    "major",
    "major_code",
    "degree_level",
    "year",
    "year_type",
    "doc_number",
    "source_url",
)


@dataclass
class DocumentMetadata:
    """Metadata cấp tài liệu, được gắn vào mọi chunk của tài liệu đó."""

    doc_type: str
    title: str
    major: str
    degree_level: str
    year: str
    source_file: str
    source_path: str
    year_type: str = "khong_ro"
    doc_number: str = ""
    major_code: str = ""
    source_url: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Chuyển sang dict (dùng cho JSON catalog và metadata Chroma)."""
        return asdict(self)

    def editable_dict(self) -> dict[str, Any]:
        """Chỉ lấy các trường có thể chỉnh tay."""
        data = self.to_dict()
        return {k: data[k] for k in EDITABLE_FIELDS}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DocumentMetadata":
        """Tạo từ dict, bỏ qua các khóa không thuộc dataclass."""
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: str(v) if v is not None else "" for k, v in data.items() if k in known})


@dataclass
class Chunk:
    """Một đoạn văn bản sẵn sàng để embed.

    Attributes:
        text: Nội dung chunk (đã gồm dòng tiêu đề ngữ cảnh ``[...]`` ở đầu).
        chunk_type: Loại chunk (``overview``, ``course_table``, ``article``, ``section``...).
        extra: Metadata riêng của chunk (chương, điều, trang, chuyên ngành...).
    """

    text: str
    chunk_type: str
    extra: dict[str, MetadataValue] = field(default_factory=dict)

    @property
    def char_count(self) -> int:
        return len(self.text)

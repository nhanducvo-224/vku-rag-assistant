"""Quét và đọc các file Markdown đã xử lý trong ``PROCESSED_DIR``."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable, Iterator
from pathlib import Path

from src import config
from src.ingestion.models import SourceDocument

logger = logging.getLogger(__name__)


def compute_hash(text: str) -> str:
    """Trả về SHA-256 (hex) của chuỗi."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class DocumentLoader:
    """Tìm mọi file ``.md`` trong thư mục dữ liệu, bỏ qua thư mục ẩn/cache.

    Args:
        root: Thư mục gốc chứa dữ liệu đã xử lý (mặc định ``config.PROCESSED_DIR``).
        pattern: Mẫu glob của file tài liệu.
        ignored_prefixes: Tên thư mục/file bắt đầu bằng các tiền tố này bị bỏ qua
            (vd ``.cache`` của bước OCR).
    """

    def __init__(
        self,
        root: Path = config.PROCESSED_DIR,
        pattern: str = config.DOCUMENT_GLOB,
        ignored_prefixes: Iterable[str] = config.IGNORED_DIR_PREFIXES,
    ) -> None:
        self.root = root
        self.pattern = pattern
        self.ignored_prefixes = tuple(ignored_prefixes)

    def _is_ignored(self, path: Path) -> bool:
        rel_parts = path.relative_to(self.root).parts
        return any(part.startswith(self.ignored_prefixes) for part in rel_parts)

    def discover(self) -> list[Path]:
        """Liệt kê (đã sắp xếp) các file tài liệu hợp lệ."""
        if not self.root.exists():
            logger.warning("Thư mục dữ liệu không tồn tại: %s", self.root)
            return []
        files = sorted(p for p in self.root.rglob(self.pattern) if p.is_file() and not self._is_ignored(p))
        seen: dict[str, Path] = {}
        unique: list[Path] = []
        for path in files:
            if path.name in seen:
                logger.warning(
                    "Trùng tên file '%s' (%s và %s) - bỏ qua file sau vì source_file phải duy nhất.",
                    path.name,
                    seen[path.name],
                    path,
                )
                continue
            seen[path.name] = path
            unique.append(path)
        return unique

    def load(self, path: Path) -> SourceDocument:
        """Đọc một file và tính hash nội dung."""
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        return SourceDocument(
            path=path,
            relative_path=path.relative_to(self.root).as_posix(),
            text=text,
            content_hash=compute_hash(text),
        )

    def iter_documents(self) -> Iterator[SourceDocument]:
        """Duyệt lần lượt từng tài liệu."""
        for path in self.discover():
            yield self.load(path)

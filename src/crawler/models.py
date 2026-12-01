"""Mô hình dữ liệu cho tài liệu được phát hiện & tải về bởi VKUCrawler."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class CrawledDocument:
    """Thông tin chuẩn hóa của một tài liệu thu thập từ ``daotao.vku.udn.vn``."""

    doc_type: str  # "ctdt" | "quy_che" | "thong_bao"
    title: str
    major: str = "Chung"
    major_code: str = ""
    degree_level: str = "Chung"
    year: str = ""
    doc_number: str = ""
    source_url: str = ""
    download_url: str = ""
    local_raw_path: str = ""  # đường dẫn tương đối theo PROJECT_ROOT (vd: data/raw/ctdt/...)
    processed_md_name: str = ""  # tên file .md dự kiến trong data/processed/<doc_type>/
    file_ext: str = ""  # ".docx" | ".pdf" | ".doc" | "folder"
    status: str = "discovered"  # "discovered" | "downloaded" | "skipped_exists" | "external_folder" | "failed"
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CrawledDocument":
        known = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        filtered = {k: v for k, v in data.items() if k in known}
        return cls(**filtered)

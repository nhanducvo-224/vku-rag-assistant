"""Trích xuất & quản lý metadata động cho tài liệu VKU.

Gồm 2 thành phần:

1. **Extractor (Strategy Pattern)** — suy luận metadata từ đường dẫn thư mục,
   tên file và vài chục dòng đầu nội dung. Mỗi loại tài liệu có một extractor
   riêng kế thừa ``BaseMetadataExtractor``; đăng ký loại mới bằng
   ``MetadataExtractor.register("doc_type", ExtractorClass)``.

2. **MetadataCatalog** — đọc/ghi ``data/metadata_catalog.json`` để người dùng
   review hoặc chỉnh tay. Mỗi mục lưu kèm bản ``_auto`` (giá trị máy trích ở
   lần chạy trước); nếu giá trị hiện tại khác ``_auto`` nghĩa là đã được sửa tay
   và sẽ được GIỮ NGUYÊN ở các lần chạy sau. Đặt ``"locked": true`` để khóa
   toàn bộ một mục.
"""

from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

from src import config
from src.ingestion.models import EDITABLE_FIELDS, DocumentMetadata, SourceDocument

logger = logging.getLogger(__name__)

GENERAL_SCOPE = "Chung"
UNKNOWN = ""

# ---------------------------------------------------------------------------
# Tiện ích xử lý chuỗi
# ---------------------------------------------------------------------------
_PAGE_MARKER_RE = re.compile(r"TRANG\s+\d+", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_TABLE_SEP_RE = re.compile(r"^\|?\s*:?-{3,}")


def clean_line(line: str) -> str:
    """Bỏ ký hiệu Markdown/HTML để so khớp regex trên văn bản thuần."""
    line = _HTML_TAG_RE.sub(" ", line)
    line = re.sub(r"^[#>\s]+", "", line)
    line = line.replace("**", "").replace("__", "")
    line = re.sub(r"(^|\s)[*_]+|[*_]+(\s|$)", r"\1\2", line)
    return re.sub(r"\s+", " ", line).strip()


def head_lines(text: str, limit: int = 60) -> list[str]:
    """Lấy ``limit`` dòng nội dung đầu tiên (đã làm sạch, bỏ thẻ trang/dòng kẻ)."""
    result: list[str] = []
    for raw in text.splitlines():
        if not raw.strip() or _TABLE_SEP_RE.match(raw.strip()) or raw.strip() == "---":
            continue
        if raw.lstrip().startswith(("<!--", "--- TRANG")) and _PAGE_MARKER_RE.search(raw):
            continue
        cleaned = clean_line(raw)
        if cleaned:
            result.append(cleaned)
        if len(result) >= limit:
            break
    return result


def to_sentence_case(name: str) -> str:
    """'Công Nghệ Thông Tin' -> 'Công nghệ thông tin' (chỉ khi chuỗi đang ở dạng Title Case)."""
    words = name.split()
    if len(words) > 1 and all(w[:1].isupper() for w in words if w[:1].isalpha()):
        return words[0] + " " + " ".join(w.lower() for w in words[1:])
    return name


def lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text else text


def clean_filename_title(stem: str) -> str:
    """Làm sạch tên file thành tiêu đề dự phòng (bỏ ngày tháng, ký tự nối)."""
    title = re.sub(r"^\d{6,8}[\s_\-]*", "", stem)
    title = re.sub(r"[_\-]+", " ", title)
    return re.sub(r"\s+", " ", title).strip() or stem


def year_from_filename(stem: str) -> str:
    """Suy ra năm từ tên file: ưu tiên dạng ngày ``DDMMYYYY`` ở đầu, sau đó số 19xx/20xx bất kỳ."""
    date_match = re.match(r"^(\d{2})(\d{2})((?:19|20)\d{2})", stem)
    if date_match and 1 <= int(date_match.group(1)) <= 31 and 1 <= int(date_match.group(2)) <= 12:
        return date_match.group(3)
    any_year = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", stem)
    return any_year.group(1) if any_year else UNKNOWN


def infer_doc_type(relative_path: str) -> str | None:
    """Suy ra doc_type từ thư mục con đầu tiên (vd ``quy_che/abc.md`` -> ``quy_che``)."""
    parts = Path(relative_path).parts
    if len(parts) < 2:
        return None
    folder = parts[0].lower().strip()
    return config.DOC_TYPE_ALIASES.get(folder, folder)


def guess_doc_type_from_content(text: str) -> str:
    """Dự phòng khi file nằm trực tiếp trong PROCESSED_DIR (không có thư mục con)."""
    sample = "\n".join(head_lines(text, 120))
    if re.search(r"chương trình đào tạo", sample, re.IGNORECASE) and re.search(r"mã học phần|học phần", text, re.I):
        return "ctdt"
    if len(re.findall(r"(?m)^\W*Điều\s+\d+", text)) >= 2:
        return "quy_che"
    return config.DEFAULT_DOC_TYPE


# ---------------------------------------------------------------------------
# Extractors (Strategy Pattern)
# ---------------------------------------------------------------------------
class BaseMetadataExtractor(ABC):
    """Lớp cơ sở: định nghĩa khung trích xuất và các hàm tiện ích dùng chung."""

    head_limit: ClassVar[int] = 60

    def extract(self, doc: SourceDocument, doc_type: str) -> DocumentMetadata:
        """Trích xuất metadata cho một tài liệu."""
        lines = head_lines(doc.text, self.head_limit)
        stem = doc.path.stem
        fields = self._extract_fields(doc, lines, stem)
        return DocumentMetadata(
            doc_type=doc_type,
            title=fields.get("title") or clean_filename_title(stem),
            major=fields.get("major") or GENERAL_SCOPE,
            degree_level=fields.get("degree_level") or GENERAL_SCOPE,
            year=fields.get("year") or UNKNOWN,
            year_type=fields.get("year_type") or ("khong_ro" if not fields.get("year") else "ban_hanh"),
            doc_number=fields.get("doc_number") or UNKNOWN,
            source_file=doc.source_file,
            source_path=doc.relative_path,
        )

    @abstractmethod
    def _extract_fields(self, doc: SourceDocument, lines: list[str], stem: str) -> dict[str, str]:
        """Trả về dict các trường đã trích (có thể thiếu - sẽ dùng giá trị mặc định)."""

    # ----- helpers dùng chung --------------------------------------------
    @staticmethod
    def find_doc_number(lines: list[str]) -> str:
        """Tìm số hiệu văn bản ở phần đầu (bỏ qua các dòng 'Căn cứ...')."""
        candidates = [ln for ln in lines if not ln.lower().startswith("căn cứ")]
        patterns = (
            r"^Số\s*:?\s*(\d+\s*/\s*[A-ZĐ0-9&\-]+)",
            r"(?:kèm theo\s+)?Quyết định số\s*(\d+\s*/\s*[A-ZĐ0-9&\-]+)",
        )
        for pattern in patterns:
            for line in candidates:
                match = re.search(pattern, line, re.IGNORECASE)
                if match:
                    return re.sub(r"\s+", "", match.group(1))
        return UNKNOWN

    @staticmethod
    def find_issue_year(lines: list[str]) -> str:
        """Năm ban hành = ngày tháng đầu tiên xuất hiện ở phần đầu (bỏ qua 'Căn cứ...')."""
        date_patterns = (
            r"ngày\s*\d{1,2}\s*tháng\s*\d{1,2}\s*năm\s*((?:19|20)\d{2})",
            r"ngày\s*\d{1,2}\s*/\s*\d{1,2}\s*/\s*((?:19|20)\d{2})",
        )
        for line in lines:
            if line.lower().startswith("căn cứ"):
                continue
            for pattern in date_patterns:
                match = re.search(pattern, line, re.IGNORECASE)
                if match:
                    return match.group(1)
        return UNKNOWN


class CTDTMetadataExtractor(BaseMetadataExtractor):
    """Chương trình đào tạo: ngành, bậc (Kỹ sư/Cử nhân), khóa tuyển sinh."""

    head_limit = 80
    _DEGREE_PATTERNS: ClassVar[tuple[str, ...]] = (
        r"Hệ đào tạo\s*:?\s*(Kỹ sư|Cử nhân)",
        r"Văn bằng tốt nghiệp\s*:?\s*\|?\s*(Kỹ sư|Cử nhân)",
        r"(?:chương trình đào tạo|đào tạo)\s+(kỹ sư|cử nhân)",
    )
    _FILENAME_DEGREE: ClassVar[dict[str, str]] = {
        "kysu": "Kỹ sư",
        "ky_su": "Kỹ sư",
        "cunhan": "Cử nhân",
        "cu_nhan": "Cử nhân",
    }

    def _extract_fields(self, doc: SourceDocument, lines: list[str], stem: str) -> dict[str, str]:
        head = "\n".join(lines)
        major = self._find_major(doc.text, lines)
        degree = self._find_degree(doc.text, head, stem)
        year, year_type = self._find_year(head, stem)
        title = self._build_title(major, degree, year, lines)
        return {
            "title": title,
            "major": major,
            "degree_level": degree,
            "year": year,
            "year_type": year_type,
            "doc_number": self.find_doc_number(lines),
        }

    @staticmethod
    def _find_major(text: str, lines: list[str]) -> str:
        raw = ""
        table = re.search(r"Tên chương trình đào tạo\s*\(tiếng Việt\)\s*:?\s*\|\s*([^|\n]+?)\s*\|", text, re.I)
        if table and table.group(1).strip():
            raw = table.group(1).strip()
        else:
            for line in lines:
                match = re.match(r"^Ngành(?:\s+đào tạo)?\s*:\s*(.+)$", line, re.IGNORECASE)
                if match:
                    raw = match.group(1).strip()
                    break
        if not raw:
            return UNKNOWN
        raw = re.sub(r"^(?:kỹ\s+sư|cử\s+nhân)\s+(?:ngành\s+)?", "", raw, flags=re.IGNORECASE).strip()
        raw = re.sub(r"\s*\((?:kỹ\s+sư|cử\s+nhân|hệ\s+[^)]+)\)\s*$", "", raw, flags=re.IGNORECASE).strip()
        return to_sentence_case(raw)

    def _find_degree(self, text: str, head: str, stem: str) -> str:
        for pattern in self._DEGREE_PATTERNS:
            match = re.search(pattern, head, re.IGNORECASE) or re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(1).capitalize()
        lowered = stem.lower()
        for token, degree in self._FILENAME_DEGREE.items():
            if token in lowered:
                return degree
        return GENERAL_SCOPE

    @staticmethod
    def _find_year(head: str, stem: str) -> tuple[str, str]:
        match = re.search(r"khoá|khóa", head, re.IGNORECASE) and re.search(
            r"kh[oó]a\s*(?:tuyển sinh)?\s*(?:năm)?\s*((?:19|20)\d{2})", head, re.IGNORECASE
        )
        if match:
            return match.group(1), "khoa_tuyen_sinh"
        file_year = year_from_filename(stem)
        if file_year:
            return file_year, "khoa_tuyen_sinh"
        return UNKNOWN, "khong_ro"

    @staticmethod
    def _build_title(major: str, degree: str, year: str, lines: list[str]) -> str:
        if not major:
            for line in lines:
                if line.upper().startswith("CHƯƠNG TRÌNH ĐÀO TẠO"):
                    return line.capitalize()
            return UNKNOWN
        degree_part = f" {degree}" if degree and degree != GENERAL_SCOPE else ""
        year_part = f" (khóa tuyển sinh {year})" if year else ""
        return f"Chương trình đào tạo{degree_part} ngành {major}{year_part}"


class AdministrativeMetadataExtractor(BaseMetadataExtractor):
    """Văn bản hành chính (quy chế, quy định, quyết định, thông báo...)."""

    _KIND_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"^(QUY ĐỊNH|QUYẾT ĐỊNH|QUY CHẾ|THÔNG BÁO|HƯỚNG DẪN|KẾ HOẠCH|CÔNG VĂN)\b\s*:?\s*(.*)$"
    )
    _SKIP_SUBJECT_RE: ClassVar[re.Pattern[str]] = re.compile(r"^(HIỆU TRƯỞNG|TRƯỞNG KHOA|GIÁM ĐỐC|\(|Căn cứ)", re.I)

    def _extract_fields(self, doc: SourceDocument, lines: list[str], stem: str) -> dict[str, str]:
        year = self.find_issue_year(lines) or year_from_filename(stem)
        return {
            "title": self._find_title(lines),
            "major": GENERAL_SCOPE,
            "degree_level": GENERAL_SCOPE,
            "year": year,
            "year_type": "ban_hanh" if year else "khong_ro",
            "doc_number": self.find_doc_number(lines),
        }

    def _find_title(self, lines: list[str]) -> str:
        for idx, line in enumerate(lines):
            match = self._KIND_RE.match(line)
            if not match or line.endswith(":"):
                continue
            kind = match.group(1).capitalize()
            subject = match.group(2).strip()
            if not subject:
                subject = next(
                    (nxt for nxt in lines[idx + 1 : idx + 4] if not self._SKIP_SUBJECT_RE.match(nxt)),
                    "",
                )
            if not subject:
                return kind
            if re.match(r"^(Về|Ban hành|V/v|Việc)\b", subject, re.IGNORECASE):
                subject = lower_first(subject)
            return f"{kind} {subject}".strip()
        return UNKNOWN


class MetadataExtractor:
    """Facade chọn extractor phù hợp theo ``doc_type`` (Strategy registry)."""

    _registry: ClassVar[dict[str, type[BaseMetadataExtractor]]] = {
        "ctdt": CTDTMetadataExtractor,
        "quy_che": AdministrativeMetadataExtractor,
        "thong_bao": AdministrativeMetadataExtractor,
    }
    _fallback: ClassVar[type[BaseMetadataExtractor]] = AdministrativeMetadataExtractor

    @classmethod
    def register(cls, doc_type: str, extractor_cls: type[BaseMetadataExtractor]) -> None:
        """Đăng ký extractor cho loại tài liệu mới."""
        cls._registry[doc_type] = extractor_cls

    def extract(self, doc: SourceDocument) -> DocumentMetadata:
        """Suy luận ``doc_type`` rồi giao cho extractor tương ứng, tự làm giàu từ ``crawl_manifest.json``."""
        doc_type = infer_doc_type(doc.relative_path) or guess_doc_type_from_content(doc.text)
        extractor = self._registry.get(doc_type, self._fallback)()
        meta = extractor.extract(doc, doc_type)

        manifest_entry = self._lookup_manifest(doc.source_file)
        if manifest_entry:
            if manifest_entry.get("source_url"):
                meta.source_url = str(manifest_entry["source_url"])
            if manifest_entry.get("major_code"):
                meta.major_code = str(manifest_entry["major_code"])
            # Bổ sung fallback chuẩn từ trang web nếu parser nội dung chưa tách được
            if (not meta.major or meta.major == GENERAL_SCOPE) and manifest_entry.get("major"):
                m_major = str(manifest_entry["major"]).strip()
                if m_major and m_major != GENERAL_SCOPE:
                    meta.major = m_major
            if (not meta.degree_level or meta.degree_level == GENERAL_SCOPE) and manifest_entry.get("degree_level"):
                m_deg = str(manifest_entry["degree_level"]).strip()
                if m_deg and m_deg != GENERAL_SCOPE:
                    meta.degree_level = m_deg
            if not meta.year and manifest_entry.get("year"):
                meta.year = str(manifest_entry["year"]).strip()
                meta.year_type = "khoa_tuyen_sinh" if doc_type == "ctdt" else "ban_hanh"
            if not meta.doc_number and manifest_entry.get("doc_number"):
                meta.doc_number = str(manifest_entry["doc_number"]).strip()
            if doc_type == "ctdt" and meta.major and meta.major != GENERAL_SCOPE:
                deg_part = f" {meta.degree_level}" if meta.degree_level and meta.degree_level != GENERAL_SCOPE else ""
                yr_part = f" (khóa tuyển sinh {meta.year})" if meta.year else ""
                meta.title = f"Chương trình đào tạo{deg_part} ngành {meta.major}{yr_part}"
            elif (not meta.title or meta.title == clean_filename_title(doc.path.stem)) and manifest_entry.get("title"):
                meta.title = str(manifest_entry["title"]).strip()

        return meta

    @staticmethod
    def _lookup_manifest(source_file: str) -> dict[str, Any] | None:
        manifest_path = config.CRAWL_MANIFEST_PATH
        if not manifest_path.exists():
            return None
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            for item in data.get("documents", []):
                if item.get("processed_md_name") == source_file:
                    return item
        except Exception:
            return None
        return None


# ---------------------------------------------------------------------------
# Catalog JSON
# ---------------------------------------------------------------------------
class MetadataCatalog:
    """Danh mục metadata có thể chỉnh tay, lưu tại ``data/metadata_catalog.json``.

    Args:
        path: Đường dẫn file JSON.
    """

    AUTO_KEY = "_auto"
    LOCK_KEY = "locked"

    def __init__(self, path: Path = config.METADATA_CATALOG_PATH) -> None:
        self.path = path
        self.documents: dict[str, dict[str, Any]] = {}
        self.load()

    def load(self) -> None:
        """Đọc catalog (nếu có). File hỏng sẽ được sao lưu và tạo lại."""
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.documents = data.get("documents", {}) if isinstance(data, dict) else {}
        except json.JSONDecodeError as exc:
            backup = self.path.with_suffix(".broken.json")
            logger.error("Catalog JSON lỗi (%s) - sao lưu sang %s và tạo mới.", exc, backup)
            backup.write_text(self.path.read_text(encoding="utf-8"), encoding="utf-8")
            self.documents = {}

    def resolve(self, auto: DocumentMetadata) -> tuple[DocumentMetadata, list[str]]:
        """Gộp metadata tự trích với chỉnh sửa thủ công trong catalog.

        Returns:
            (metadata cuối cùng, danh sách trường đang giữ giá trị chỉnh tay)
        """
        auto_values = auto.editable_dict()
        entry = self.documents.get(auto.source_file)
        if entry is None:
            self.documents[auto.source_file] = {**auto.to_dict(), self.LOCK_KEY: False, self.AUTO_KEY: auto_values}
            return auto, []

        previous_auto: dict[str, Any] = entry.get(self.AUTO_KEY) or {}
        locked = bool(entry.get(self.LOCK_KEY, False))
        final_values: dict[str, Any] = {}
        manual_fields: list[str] = []
        for field_name in EDITABLE_FIELDS:
            current = entry.get(field_name)
            is_manual = locked or (
                current is not None and (field_name not in previous_auto or current != previous_auto[field_name])
            )
            if is_manual and current is not None:
                final_values[field_name] = current
                if current != auto_values[field_name]:
                    manual_fields.append(field_name)
            else:
                final_values[field_name] = auto_values[field_name]

        final = DocumentMetadata.from_dict({**auto.to_dict(), **final_values})
        entry.update(final.to_dict())
        entry[self.AUTO_KEY] = auto_values
        entry.setdefault(self.LOCK_KEY, False)
        return final, manual_fields

    def update_stats(self, source_file: str, **stats: Any) -> None:
        """Ghi thông tin lần nạp (số chunk, hash, thời điểm...)."""
        self.documents.setdefault(source_file, {}).update(stats)

    def remove(self, source_file: str) -> None:
        """Xóa mục của file không còn tồn tại (trừ khi đã bị khóa)."""
        entry = self.documents.get(source_file)
        if entry and not entry.get(self.LOCK_KEY):
            del self.documents[source_file]

    def save(self) -> None:
        """Ghi catalog ra JSON (UTF-8, giữ nguyên tiếng Việt, sắp xếp theo đường dẫn)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        ordered = dict(sorted(self.documents.items(), key=lambda kv: str(kv[1].get("source_path", kv[0]))))
        payload = {
            "_note": (
                "Có thể sửa tay các trường: " + ", ".join(EDITABLE_FIELDS) + ". "
                "Giá trị khác với '_auto' được coi là chỉnh tay và sẽ được giữ ở lần ingest sau. "
                "Đặt 'locked': true để khóa toàn bộ mục. Sau khi sửa, chạy lại ingest để cập nhật vector store."
            ),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "documents": ordered,
        }
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

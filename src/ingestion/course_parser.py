"""Parser trích xuất động bảng học phần (Phụ lục A) từ mọi tài liệu CTĐT (.md).

Thiết kế tổng quát cho toàn trường (không hardcode 4 file mẫu):
    * Tự dò bảng học phần có 2 dòng tiêu đề cột (dòng nhóm + dòng chi tiết).
    * Ánh xạ động chỉ số cột theo tên cột (hỗ trợ cả mẫu 2 cột Loại HP lẫn 3 cột,
      ký hiệu ``x`` hay số ``1``/``2``, tín chỉ đặc biệt ``*4``/``*8`` của GDTC/GDQP).
    * Tự theo dõi ngữ cảnh phân cấp: ``knowledge_block``, ``sub_group``, ``specialization``.
    * Tự tính ``academic_year`` từ ``semester`` (HK 1-2 -> Năm 1, ..., HK 9 -> Năm 5).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from src.ingestion.models import DocumentMetadata, SourceDocument

logger = logging.getLogger(__name__)

_TABLE_SEP_RE = re.compile(r"^\|\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$")
_SPEC_PREFIX_RE = re.compile(
    r"^(?:định\s+hướng\s*/\s*chuyên\s+ngành|định\s+hướng|chuyên\s+ngành)\s*[:\-]?\s*",
    re.IGNORECASE,
)


def normalize_ascii(text: str) -> str:
    """Chuẩn hóa về chữ thường không dấu để tìm kiếm không nhạy dấu/chữ hoa."""
    if not text:
        return ""
    s = unicodedata.normalize("NFD", text.lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.replace("đ", "d")
    return re.sub(r"\s+", " ", s).strip()


def _clean_cell(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", value or "")).strip()


def _split_md_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [_clean_cell(c) for c in stripped.split("|")]


def _parse_credit_value(raw: str) -> tuple[float | None, bool]:
    """Chuyển chuỗi tín chỉ (vd: '2', '1.5', '*4') -> ``(float_val, is_starred)``."""
    text = _clean_cell(raw)
    if not text:
        return None, False
    is_starred = "*" in text
    num_str = text.replace("*", "").replace(",", ".").strip()
    try:
        return float(num_str), is_starred
    except ValueError:
        m = re.search(r"\d+(?:\.\d+)?", num_str)
        if m:
            return float(m.group(0)), is_starred
        return None, is_starred


def _parse_semester(raw: str) -> int | None:
    text = _clean_cell(raw)
    if not text:
        return None
    m = re.search(r"\d+", text)
    if not m:
        return None
    val = int(m.group(0))
    return val if 1 <= val <= 12 else None


def _semester_to_year(semester: int | None) -> int | None:
    if semester is None or semester < 1:
        return None
    return (semester + 1) // 2


def _smart_title_case(text: str) -> str:
    """Chuyển tiêu đề viết hoa toàn bộ (vd: HỆ THỐNG THÔNG MINH) sang chữ thường gọn đẹp."""
    cleaned = _clean_cell(text)
    if not cleaned:
        return ""
    letters = [ch for ch in cleaned if ch.isalpha()]
    if letters and all(ch.isupper() for ch in letters):
        return cleaned[0].upper() + cleaned[1:].lower()
    return cleaned


def _detect_columns(header_row_1: list[str], header_row_2: list[str]) -> dict[str, int] | None:
    """Ánh xạ động vị trí cột từ 2 dòng tiêu đề bảng học phần."""
    cols: dict[str, int] = {}
    num_cols = max(len(header_row_1), len(header_row_2))

    for idx in range(num_cols):
        h1 = normalize_ascii(header_row_1[idx]) if idx < len(header_row_1) else ""
        h2 = normalize_ascii(header_row_2[idx]) if idx < len(header_row_2) else ""
        label = h2 or h1

        if not label:
            continue
        if "ma hp" in label or "ma hoc phan" in label:
            cols.setdefault("code", idx)
        elif label in ("hoc phan", "ten hoc phan") or "ten hoc phan" in label:
            cols.setdefault("name", idx)
        elif label in ("lt", "ly thuyet") or "ly thuyet" in label:
            cols.setdefault("theory", idx)
        elif label in ("th", "thuc hanh") or "thuc hanh" in label:
            cols.setdefault("practice", idx)
        elif label in ("tong", "tong so") or "tong so" in label:
            cols.setdefault("total", idx)
        elif "tu chon" in label and "bat buoc" in label:
            cols.setdefault("elective_required", idx)
        elif ("tu chon" in label or "tu do" in label) and "bat buoc" not in label:
            cols.setdefault("elective_free", idx)
        elif "bat buoc" in label:
            cols.setdefault("mandatory", idx)
        elif "tien quyet" in label:
            cols.setdefault("prerequisite", idx)
        elif "hoc truoc" in label:
            cols.setdefault("prior", idx)
        elif "song hanh" in label:
            cols.setdefault("corequisite", idx)
        elif "hoc ky" in label or "hoc ki" in label:
            cols.setdefault("semester", idx)
        elif "ghi chu" in label:
            cols.setdefault("note", idx)

    if "code" not in cols or "name" not in cols or "total" not in cols:
        return None
    return cols


def _normalize_knowledge_block(heading: str) -> str | None:
    """Chuẩn hóa tên khối kiến thức lớn về nhóm thống nhất để dễ lọc đa ngành."""
    norm = normalize_ascii(heading)
    if not norm:
        return None
    # Bỏ qua tiêu đề bao ngoài "Kiến thức giáo dục chuyên nghiệp"
    if "giao duc chuyen nghiep" in norm:
        return None
    if "dai cuong" in norm:
        return "Đại cương"
    if "bo tro" in norm and "tu chon" not in norm:
        return "Bổ trợ"
    if "co so nganh" in norm:
        return "Cơ sở ngành"
    if "thuc tap" in norm and ("do an tot nghiep" in norm or "tot nghiep" in norm):
        return "Thực tập & Đồ án tốt nghiệp"
    if (
        "kien thuc chuyen nganh" in norm
        and "bat buoc" not in norm
        and "tu chon" not in norm
        and "co so chuyen nganh" not in norm
    ):
        return "Chuyên ngành"
    return None


def _extract_specialization(heading: str) -> str | None:
    norm = normalize_ascii(heading)
    if norm.startswith(("dinh huong", "chuyen nganh")):
        stripped = _SPEC_PREFIX_RE.sub("", heading).strip()
        return _smart_title_case(stripped) if stripped else None
    return None


def _get_cell(cells: list[str], idx: int | None) -> str:
    if idx is None or idx >= len(cells):
        return ""
    return cells[idx]


def _resolve_course_type(
    cells: list[str],
    cols: dict[str, int],
    sub_group: str,
    specialization: str,
) -> str:
    mand = _get_cell(cells, cols.get("mandatory"))
    elec_req = _get_cell(cells, cols.get("elective_required"))
    elec_free = _get_cell(cells, cols.get("elective_free"))

    if mand:
        return "Bắt buộc"
    if elec_req:
        return "Tự chọn bắt buộc"
    if elec_free:
        sg_norm = normalize_ascii(sub_group)
        if "tu chon bat buoc" in sg_norm:
            return "Tự chọn bắt buộc"
        if "tu chon tu do" in sg_norm:
            return "Tự chọn tự do"
        return "Tự chọn"

    # Fallback khi bảng gốc bỏ trống dấu x ở một số dòng (vd: chuyên ngành Game)
    sg_norm = normalize_ascii(sub_group)
    if "tu chon tu do" in sg_norm:
        return "Tự chọn tự do"
    if "tu chon" in sg_norm:
        return "Tự chọn bắt buộc" if "bat buoc" in sg_norm else "Tự chọn"
    if "bat buoc" in sg_norm:
        return "Tự chọn bắt buộc" if specialization != "Chung" else "Bắt buộc"
    return "Bắt buộc"


@dataclass
class CourseRecord:
    """Một bản ghi học phần chuẩn hóa trích xuất từ bảng Phụ lục A của CTĐT."""

    source_file: str
    title: str
    major: str
    degree_level: str
    year: str
    course_code: str
    course_name: str
    theory_credits: float
    practice_credits: float
    total_credits: float
    credits_raw: str
    is_non_gpa_credit: bool
    course_type: str
    prerequisites: str
    prior_courses: str
    corequisites: str
    semester: int | None
    academic_year: int | None
    knowledge_block: str
    sub_group: str
    specialization: str
    note: str

    def to_db_row(self) -> dict[str, Any]:
        return {
            "source_file": self.source_file,
            "title": self.title,
            "major": self.major,
            "major_norm": normalize_ascii(self.major),
            "degree_level": self.degree_level,
            "year": self.year,
            "course_code": self.course_code,
            "course_code_norm": normalize_ascii(self.course_code),
            "course_name": self.course_name,
            "course_name_norm": normalize_ascii(self.course_name),
            "theory_credits": self.theory_credits,
            "practice_credits": self.practice_credits,
            "total_credits": self.total_credits,
            "credits_raw": self.credits_raw,
            "is_non_gpa_credit": 1 if self.is_non_gpa_credit else 0,
            "course_type": self.course_type,
            "course_type_norm": normalize_ascii(self.course_type),
            "prerequisites": self.prerequisites,
            "prerequisites_norm": normalize_ascii(self.prerequisites),
            "prior_courses": self.prior_courses,
            "prior_courses_norm": normalize_ascii(self.prior_courses),
            "corequisites": self.corequisites,
            "corequisites_norm": normalize_ascii(self.corequisites),
            "semester": self.semester,
            "academic_year": self.academic_year,
            "knowledge_block": self.knowledge_block,
            "knowledge_block_norm": normalize_ascii(self.knowledge_block),
            "sub_group": self.sub_group,
            "sub_group_norm": normalize_ascii(self.sub_group),
            "specialization": self.specialization,
            "specialization_norm": normalize_ascii(self.specialization),
            "note": self.note,
        }


def parse_courses_from_ctdt(doc: SourceDocument, meta: DocumentMetadata) -> list[CourseRecord]:
    """Đọc toàn bộ bảng học phần trong một tài liệu CTĐT và trả về danh sách ``CourseRecord``."""
    lines = doc.text.splitlines()
    records: list[CourseRecord] = []

    i = 0
    n = len(lines)
    while i < n - 2:
        line = lines[i].strip()
        if not line.startswith("|"):
            i += 1
            continue

        # Tìm cấu trúc bảng: header_1 -> separator -> header_2 (hoặc data)
        if not _TABLE_SEP_RE.match(lines[i + 1].strip()):
            i += 1
            continue

        header_1 = _split_md_row(line)
        header_2 = _split_md_row(lines[i + 2].strip()) if lines[i + 2].strip().startswith("|") else []
        cols = _detect_columns(header_1, header_2)

        if cols is None:
            # Không phải bảng học phần chi tiết (vd: bảng tổng hợp khối kiến thức) -> lướt qua
            i += 2
            while i < n and lines[i].strip().startswith("|"):
                i += 1
            continue

        # Xác định dòng bắt đầu dữ liệu (bỏ qua dòng header_2 nếu là sub-header)
        h2_norm = " ".join(normalize_ascii(c) for c in header_2)
        if any(tok in h2_norm for tok in ("ly thuyet", "lt", "bat buoc", "tien quyet", "hoc truoc")):
            data_start = i + 3
        else:
            data_start = i + 2

        knowledge_block = "Chung"
        sub_group = ""
        specialization = "Chung"

        j = data_start
        while j < n and lines[j].strip().startswith("|"):
            cells = _split_md_row(lines[j])
            j += 1
            if not any(cells):
                continue

            first_col = normalize_ascii(cells[0]) if cells else ""
            code_cell = _get_cell(cells, cols.get("code"))
            name_cell = _get_cell(cells, cols.get("name"))

            # Bỏ qua dòng tổng cộng cuối bảng
            if "tong cong" in first_col or "tong cong" in normalize_ascii(code_cell):
                continue

            # Dòng tiêu đề phân cấp (cột tên học phần rỗng, cột mã/cột 1 chứa tiêu đề mục)
            if not name_cell and code_cell:
                new_block = _normalize_knowledge_block(code_cell)
                if new_block:
                    knowledge_block = new_block
                    sub_group = ""
                    specialization = "Chung"
                    continue

                new_spec = _extract_specialization(code_cell)
                if new_spec:
                    specialization = new_spec
                    sub_group = ""
                    continue

                # Nhóm con bên trong khối kiến thức hoặc chuyên ngành
                sub_group = _smart_title_case(code_cell)
                continue

            if not name_cell:
                continue

            # Dòng học phần thực tế
            total_val, total_starred = _parse_credit_value(_get_cell(cells, cols.get("total")))
            theory_val, theory_starred = _parse_credit_value(_get_cell(cells, cols.get("theory")))
            practice_val, practice_starred = _parse_credit_value(_get_cell(cells, cols.get("practice")))

            is_non_gpa = total_starred or theory_starred or practice_starred
            if total_val is None:
                total_val = (theory_val or 0.0) + (practice_val or 0.0)

            credits_raw = _get_cell(cells, cols.get("total")) or (
                f"*{int(total_val)}" if is_non_gpa else f"{total_val:g}"
            )
            semester = _parse_semester(_get_cell(cells, cols.get("semester")))
            academic_year = _semester_to_year(semester)
            course_type = _resolve_course_type(cells, cols, sub_group, specialization)

            records.append(
                CourseRecord(
                    source_file=meta.source_file,
                    title=meta.title,
                    major=meta.major,
                    degree_level=meta.degree_level,
                    year=meta.year,
                    course_code=code_cell,
                    course_name=name_cell,
                    theory_credits=theory_val or 0.0,
                    practice_credits=practice_val or 0.0,
                    total_credits=total_val,
                    credits_raw=credits_raw,
                    is_non_gpa_credit=is_non_gpa,
                    course_type=course_type,
                    prerequisites=_get_cell(cells, cols.get("prerequisite")),
                    prior_courses=_get_cell(cells, cols.get("prior")),
                    corequisites=_get_cell(cells, cols.get("corequisite")),
                    semester=semester,
                    academic_year=academic_year,
                    knowledge_block=knowledge_block,
                    sub_group=sub_group,
                    specialization=specialization,
                    note=_get_cell(cells, cols.get("note")),
                )
            )

        i = j

    logger.info(
        "CourseParser: trích xuất %d bản ghi học phần từ '%s' (ngành=%s).",
        len(records),
        meta.source_file,
        meta.major,
    )
    return records

"""Bộ chia văn bản Markdown theo dòng, nhận biết bảng biểu (dùng chung cho mọi chunker).

Nguyên tắc:
    * Không bao giờ cắt giữa một dòng (dòng bảng = 1 hàng dữ liệu).
    * Khi một bảng bị chia sang chunk mới -> LẶP LẠI dòng tiêu đề cột của bảng.
    * Với văn xuôi -> mang theo một phần đuôi chunk trước (overlap) để giữ mạch.
    * Dòng heading đứng cuối chunk được đẩy sang chunk sau (tránh heading "mồ côi").
    * Bảng bị ngắt bởi thẻ phân trang nhưng có cùng tiêu đề -> coi là MỘT bảng
      (bỏ dòng tiêu đề lặp lại do OCR từng trang).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

TABLE_SEP_RE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.;!?])\s+")


@dataclass
class Line:
    """Một dòng văn bản kèm ngữ cảnh.

    Attributes:
        text: Nội dung dòng (giữ nguyên Markdown).
        page: Số trang gốc (nếu tài liệu có thẻ phân trang).
        context: Nhãn ngữ cảnh con (mục, nhóm học phần...) - dùng dựng header chunk.
        is_table_row: Dòng thuộc một bảng Markdown.
        is_table_header: Dòng là tiêu đề cột (hoặc dòng kẻ ``---``) của bảng.
        table_header: Các dòng tiêu đề của bảng chứa dòng này.
        skip: Bỏ qua khi chia (tiêu đề bảng bị lặp do phân trang).
        carried: Dòng được sao chép từ chunk trước (overlap / tiêu đề lặp lại).
    """

    text: str
    page: int | None = None
    context: str = ""
    is_table_row: bool = False
    is_table_header: bool = False
    table_header: tuple[str, ...] | None = None
    skip: bool = False
    carried: bool = False

    @property
    def is_blank(self) -> bool:
        return not self.text.strip()

    @property
    def is_heading(self) -> bool:
        return self.text.lstrip().startswith("#")


def is_table_line(text: str) -> bool:
    stripped = text.strip()
    return stripped.startswith("|") and stripped.count("|") >= 2


def split_row(text: str) -> list[str]:
    """Tách một dòng bảng Markdown thành danh sách ô (đã strip)."""
    stripped = text.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _header_signature(header: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(c.lower().strip("*: ") for c in split_row(header[0]))


def annotate_tables(lines: list[Line]) -> list[Line]:
    """Đánh dấu các dòng bảng, xác định dòng tiêu đề và gộp bảng bị ngắt trang.

    Tiêu đề bảng gồm: dòng đầu + dòng kẻ ``---`` + (tùy chọn) dòng tiêu đề phụ
    có ô đầu giống dòng đầu (bảng gộp ô 2 tầng như bảng học phần CTĐT).
    """
    n = len(lines)
    i = 0
    prev_header: tuple[str, ...] | None = None
    prev_end = -1
    while i < n:
        if not is_table_line(lines[i].text):
            i += 1
            continue
        j = i
        while j < n and is_table_line(lines[j].text):
            j += 1
        rows = lines[i:j]
        header_count = 1
        if len(rows) > 1 and TABLE_SEP_RE.match(rows[1].text.strip()):
            header_count = 2
            first_cells = split_row(rows[0].text)
            if len(rows) > 2 and first_cells and first_cells[0]:
                if split_row(rows[2].text)[0] == first_cells[0]:
                    header_count = 3
        header = tuple(r.text for r in rows[:header_count])
        gap_is_blank = all(lines[k].is_blank for k in range(prev_end + 1, i))
        continuation = (
            prev_header is not None
            and header_count >= 2
            and gap_is_blank
            and _header_signature(header) == _header_signature(prev_header)
        )
        active_header = prev_header if continuation and prev_header else header
        for k, row in enumerate(rows):
            row.is_table_row = True
            row.table_header = active_header
            if k < header_count:
                if continuation:
                    row.skip = True
                else:
                    row.is_table_header = True
        prev_header, prev_end = active_header, j - 1
        i = j
    return lines


class LineSplitter:
    """Chia danh sách ``Line`` thành các nhóm có độ dài tối đa ``max_chars``.

    Args:
        max_chars: Độ dài tối đa (ký tự) phần thân của một chunk.
        overlap_chars: Độ dài overlap tối đa cho văn xuôi.
    """

    def __init__(self, max_chars: int, overlap_chars: int) -> None:
        self.max_chars = max_chars
        self.overlap_chars = overlap_chars

    # ------------------------------------------------------------------ public
    def split(self, lines: list[Line]) -> list[list[Line]]:
        """Chia các dòng (đã ``annotate_tables``) thành nhiều nhóm."""
        groups: list[list[Line]] = []
        current: list[Line] = []
        size = 0
        for line in self._explode_long_lines(lines):
            if line.skip:
                continue
            add = len(line.text) + 1
            if current and size + add > self.max_chars and self._has_new_content(current):
                current, pending = self._detach_trailing_headings(current)
                groups.append(current)
                current = self._carry_over(current, line) + pending
                size = sum(len(x.text) + 1 for x in current)
            current.append(line)
            size += add
        if self._has_new_content(current):
            groups.append(current)
        return [self._trim(g) for g in groups if self._trim(g)]

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _has_new_content(group: list[Line]) -> bool:
        return any(not ln.carried and not ln.is_blank and not ln.is_table_header and not ln.is_heading for ln in group)

    @staticmethod
    def _trim(group: list[Line]) -> list[Line]:
        start, end = 0, len(group)
        while start < end and group[start].is_blank:
            start += 1
        while end > start and group[end - 1].is_blank:
            end -= 1
        return group[start:end]

    @staticmethod
    def _detach_trailing_headings(group: list[Line]) -> tuple[list[Line], list[Line]]:
        """Tách heading nằm cuối nhóm để chuyển sang nhóm sau."""
        pending: list[Line] = []
        body = list(group)
        while body and (body[-1].is_blank or (body[-1].is_heading and not body[-1].carried)):
            pending.insert(0, body.pop())
        if not LineSplitter._has_new_content(body):
            return group, []
        return body, [ln for ln in pending if not ln.is_blank]

    def _carry_over(self, previous: list[Line], next_line: Line) -> list[Line]:
        """Sinh phần mở đầu cho chunk mới: tiêu đề bảng lặp lại hoặc overlap văn xuôi."""
        if next_line.is_table_row and not next_line.is_table_header and next_line.table_header:
            return [
                replace(
                    next_line,
                    text=h,
                    is_table_header=True,
                    carried=True,
                    skip=False,
                )
                for h in next_line.table_header
            ]
        tail: list[Line] = []
        total = 0
        for ln in reversed(previous):
            if ln.carried or ln.is_table_row:
                break
            if ln.is_blank:
                continue
            if total + len(ln.text) > self.overlap_chars:
                if not tail:  # dòng cuối quá dài -> lấy vài câu cuối
                    sentences = SENTENCE_SPLIT_RE.split(ln.text)
                    picked: list[str] = []
                    for sentence in reversed(sentences[1:]):
                        if sum(len(s) for s in picked) + len(sentence) > self.overlap_chars:
                            break
                        picked.insert(0, sentence)
                    if picked:
                        tail.append(replace(ln, text="… " + " ".join(picked), carried=True))
                break
            tail.insert(0, replace(ln, carried=True))
            total += len(ln.text)
        return tail

    def _explode_long_lines(self, lines: list[Line]) -> list[Line]:
        """Chia dòng văn xuôi quá dài thành nhiều dòng theo câu."""
        result: list[Line] = []
        limit = int(self.max_chars * 0.9)
        for ln in lines:
            if ln.is_table_row or len(ln.text) <= limit:
                result.append(ln)
                continue
            buffer = ""
            for sentence in SENTENCE_SPLIT_RE.split(ln.text):
                if buffer and len(buffer) + len(sentence) + 1 > limit:
                    result.append(replace(ln, text=buffer))
                    buffer = sentence
                else:
                    buffer = f"{buffer} {sentence}".strip()
            if buffer:
                result.append(replace(ln, text=buffer))
        return result

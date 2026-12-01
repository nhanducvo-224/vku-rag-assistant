"""CourseStore: Lưu trữ & truy vấn học phần có cấu trúc bằng SQLite (``data/courses.db``)."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any

from src import config
from src.ingestion.course_parser import CourseRecord, normalize_ascii

logger = logging.getLogger(__name__)

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_file TEXT NOT NULL,
    title TEXT NOT NULL,
    major TEXT NOT NULL,
    major_norm TEXT NOT NULL,
    degree_level TEXT DEFAULT '',
    year TEXT DEFAULT '',
    course_code TEXT DEFAULT '',
    course_code_norm TEXT DEFAULT '',
    course_name TEXT NOT NULL,
    course_name_norm TEXT NOT NULL,
    theory_credits REAL DEFAULT 0,
    practice_credits REAL DEFAULT 0,
    total_credits REAL DEFAULT 0,
    credits_raw TEXT DEFAULT '',
    is_non_gpa_credit INTEGER DEFAULT 0,
    course_type TEXT DEFAULT '',
    course_type_norm TEXT DEFAULT '',
    prerequisites TEXT DEFAULT '',
    prerequisites_norm TEXT DEFAULT '',
    prior_courses TEXT DEFAULT '',
    prior_courses_norm TEXT DEFAULT '',
    corequisites TEXT DEFAULT '',
    corequisites_norm TEXT DEFAULT '',
    semester INTEGER,
    academic_year INTEGER,
    knowledge_block TEXT DEFAULT '',
    knowledge_block_norm TEXT DEFAULT '',
    sub_group TEXT DEFAULT '',
    sub_group_norm TEXT DEFAULT '',
    specialization TEXT DEFAULT 'Chung',
    specialization_norm TEXT DEFAULT 'chung',
    note TEXT DEFAULT ''
);
"""

_CREATE_INDEXES_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_courses_source ON courses(source_file);",
    "CREATE INDEX IF NOT EXISTS idx_courses_major ON courses(major_norm);",
    "CREATE INDEX IF NOT EXISTS idx_courses_semester ON courses(semester);",
    "CREATE INDEX IF NOT EXISTS idx_courses_year ON courses(academic_year);",
    "CREATE INDEX IF NOT EXISTS idx_courses_block ON courses(knowledge_block_norm);",
    "CREATE INDEX IF NOT EXISTS idx_courses_code ON courses(course_code_norm);",
)


class CourseStore:
    """Quản lý CSDL SQLite ``data/courses.db`` cho toàn bộ bảng học phần CTĐT."""

    def __init__(self, db_path: Path = config.COURSES_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(_CREATE_TABLE_SQL)
            for idx_sql in _CREATE_INDEXES_SQL:
                conn.execute(idx_sql)
            conn.commit()

    # ------------------------------------------------------------------ writes
    def reset(self) -> None:
        """Xóa toàn bộ bảng ``courses`` và tạo lại từ đầu."""
        with self._connect() as conn:
            conn.execute("DROP TABLE IF EXISTS courses;")
            conn.commit()
        self._init_schema()

    def delete_by_source(self, source_file: str) -> int:
        """Xóa mọi học phần thuộc một file CTĐT."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM courses WHERE source_file = ?", (source_file,))
            conn.commit()
            return cur.rowcount

    def upsert_courses(self, source_file: str, records: list[CourseRecord]) -> int:
        """Thay thế toàn bộ học phần của ``source_file`` bằng ``records`` mới."""
        rows = [r.to_db_row() for r in records]
        with self._connect() as conn:
            conn.execute("DELETE FROM courses WHERE source_file = ?", (source_file,))
            if rows:
                cols = list(rows[0].keys())
                placeholders = ", ".join("?" for _ in cols)
                col_list = ", ".join(cols)
                conn.executemany(
                    f"INSERT INTO courses ({col_list}) VALUES ({placeholders})",
                    [tuple(row[c] for c in cols) for row in rows],
                )
            conn.commit()
        return len(rows)

    # ------------------------------------------------------------------- reads
    def count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM courses").fetchone()
            return int(row["cnt"]) if row else 0

    def count_by_source(self, source_file: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM courses WHERE source_file = ?",
                (source_file,),
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def list_counts_by_source(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT source_file, COUNT(*) AS cnt FROM courses GROUP BY source_file ORDER BY source_file"
            ).fetchall()
            return {str(r["source_file"]): int(r["cnt"]) for r in rows}

    def list_distinct_values(self) -> dict[str, list[str]]:
        """Trả về danh sách động các ngành, năm/khóa, khối kiến thức và chuyên ngành hiện có."""
        with self._connect() as conn:
            majors = [
                str(r[0])
                for r in conn.execute("SELECT DISTINCT major FROM courses WHERE major != '' ORDER BY major").fetchall()
            ]
            years = [
                str(r[0])
                for r in conn.execute("SELECT DISTINCT year FROM courses WHERE year != '' ORDER BY year DESC").fetchall()
            ]
            blocks = [
                str(r[0])
                for r in conn.execute(
                    "SELECT DISTINCT knowledge_block FROM courses WHERE knowledge_block != '' ORDER BY knowledge_block"
                ).fetchall()
            ]
            specs = [
                str(r[0])
                for r in conn.execute(
                    "SELECT DISTINCT specialization FROM courses WHERE specialization != '' ORDER BY specialization"
                ).fetchall()
            ]
        return {
            "majors": majors,
            "years": years,
            "knowledge_blocks": blocks,
            "specializations": specs,
        }

    def query_courses(self, filters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Truy vấn học phần bằng parameterized SQL an toàn, hỗ trợ lọc kết hợp nhiều tiêu chí."""
        f = filters or {}
        clauses: list[str] = []
        params: list[Any] = []

        # 1. Ngành học (ưu tiên khớp chính xác major_norm để tránh 'Trí tuệ nhân tạo' kéo lẫn 'Robot và trí tuệ nhân tạo')
        majors = [normalize_ascii(str(m)) for m in (f.get("majors") or []) if str(m).strip()]
        if majors:
            with self._connect() as conn:
                existing_norms = {
                    str(r[0])
                    for r in conn.execute("SELECT DISTINCT major_norm FROM courses").fetchall()
                }
            major_parts: list[str] = []
            for m in majors:
                if m in existing_norms:
                    major_parts.append("major_norm = ?")
                    params.append(m)
                else:
                    major_parts.append("major_norm LIKE ?")
                    params.append(f"%{m}%")
            clauses.append(f"({' OR '.join(major_parts)})")

        # 2. Khóa tuyển sinh / Năm ban hành
        years = [str(y).strip() for y in (f.get("years") or []) if str(y).strip()]
        if years:
            placeholders = ", ".join("?" for _ in years)
            clauses.append(f"year IN ({placeholders})")
            params.extend(years)

        # 3. File nguồn cụ thể
        source_file = str(f.get("source_file") or "").strip()
        if source_file:
            clauses.append("source_file = ?")
            params.append(source_file)

        # 4. Học kỳ (1..9)
        semesters = [int(s) for s in (f.get("semesters") or []) if str(s).strip().isdigit()]
        if semesters:
            placeholders = ", ".join("?" for _ in semesters)
            clauses.append(f"semester IN ({placeholders})")
            params.extend(semesters)

        # 5. Năm học (1..5)
        academic_years = [int(y) for y in (f.get("academic_years") or []) if str(y).strip().isdigit()]
        if academic_years:
            placeholders = ", ".join("?" for _ in academic_years)
            clauses.append(f"academic_year IN ({placeholders})")
            params.extend(academic_years)

        # 6. Khối kiến thức
        blocks = [normalize_ascii(str(b)) for b in (f.get("knowledge_blocks") or []) if str(b).strip()]
        if blocks:
            sub = " OR ".join("knowledge_block_norm LIKE ?" for _ in blocks)
            clauses.append(f"({sub})")
            params.extend(f"%{b}%" for b in blocks)

        # 7. Chuyên ngành / Định hướng
        specs = [normalize_ascii(str(s)) for s in (f.get("specializations") or []) if str(s).strip()]
        if specs:
            sub = " OR ".join("specialization_norm LIKE ?" for _ in specs)
            clauses.append(f"({sub})")
            params.extend(f"%{s}%" for s in specs)

        # 8. Loại học phần (bắt buộc / tự chọn)
        course_types = [normalize_ascii(str(t)) for t in (f.get("course_types") or []) if str(t).strip()]
        if course_types:
            ct_parts: list[str] = []
            for ct in course_types:
                if ct == "bat buoc":
                    ct_parts.append("course_type_norm = 'bat buoc'")
                elif ct == "tu chon":
                    ct_parts.append("course_type_norm LIKE '%tu chon%'")
                else:
                    ct_parts.append("course_type_norm LIKE ?")
                    params.append(f"%{ct}%")
            clauses.append(f"({' OR '.join(ct_parts)})")

        # 9. Số tín chỉ (chính xác hoặc min/max)
        total_credits = f.get("total_credits")
        if total_credits is not None:
            if isinstance(total_credits, dict):
                if total_credits.get("min") is not None:
                    clauses.append("total_credits >= ?")
                    params.append(float(total_credits["min"]))
                if total_credits.get("max") is not None:
                    clauses.append("total_credits <= ?")
                    params.append(float(total_credits["max"]))
            else:
                clauses.append("ABS(total_credits - ?) < 0.01")
                params.append(float(total_credits))

        # 10. Có thực hành hay không
        has_practice = f.get("has_practice")
        if has_practice is True:
            clauses.append("practice_credits > 0")
        elif has_practice is False:
            clauses.append("practice_credits = 0")

        # 11. Mã học phần & từ khóa tên học phần
        codes = [normalize_ascii(str(c)) for c in (f.get("course_codes") or []) if str(c).strip()]
        name_kws = [normalize_ascii(str(k)) for k in (f.get("course_name_keywords") or []) if str(k).strip()]
        if codes and name_kws:
            code_sub = " OR ".join("course_code_norm = ?" for _ in codes)
            kw_sub = " OR ".join("course_name_norm LIKE ?" for _ in name_kws)
            clauses.append(f"(({code_sub}) OR ({kw_sub}))")
            params.extend(codes)
            params.extend(f"%{k}%" for k in name_kws)
        elif codes:
            code_sub = " OR ".join("course_code_norm = ?" for _ in codes)
            clauses.append(f"({code_sub})")
            params.extend(codes)
        elif name_kws:
            kw_sub = " OR ".join("course_name_norm LIKE ?" for _ in name_kws)
            clauses.append(f"({kw_sub})")
            params.extend(f"%{k}%" for k in name_kws)

        # 12. Điều kiện học trước / tiên quyết (vd: học trước CS2001)
        req_prior = normalize_ascii(str(f.get("requires_prior_course") or ""))
        if req_prior:
            clauses.append(
                "(prior_courses_norm LIKE ? OR prerequisites_norm LIKE ? OR corequisites_norm LIKE ?)"
            )
            like_val = f"%{req_prior}%"
            params.extend([like_val, like_val, like_val])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT
                source_file, title, major, degree_level, year,
                course_code, course_name,
                theory_credits, practice_credits, total_credits, credits_raw, is_non_gpa_credit,
                course_type, prerequisites, prior_courses, corequisites,
                semester, academic_year,
                knowledge_block, sub_group, specialization, note
            FROM courses
            {where_sql}
            ORDER BY major, COALESCE(semester, 99), id
        """
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

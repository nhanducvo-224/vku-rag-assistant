"""VKUCrawler: Cào lịch sự CTĐT & Quy chế - Quy định từ ``https://daotao.vku.udn.vn``.

Hỗ trợ:
    * Quét bảng CTĐT tại ``/ctdt`` để lấy đúng tên ngành, mã ngành, bậc đào tạo và
      duyệt đệ quy thư mục Google Drive công khai chứa toàn bộ file ``.docx``/``.pdf``.
    * Quét bảng văn bản tại ``/quyche-quydinh`` để lấy số hiệu, trích yếu, năm ban hành
      và link tải trực tiếp ``.pdf`` (cũng như ghi nhận link thư mục ngoài).
    * Chế độ ``--dry-run`` (chỉ khảo sát + ghi ``data/crawl_manifest.json``).
    * Nghỉ lịch sự 1.5s giữa các request, bỏ qua file đã có sẵn (bảo toàn 4 file mồi).
"""

from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from src import config
from src.crawler.models import CrawledDocument

logger = logging.getLogger(__name__)

_GDRIVE_FOLDER_RE = re.compile(r"drive\.google\.com/drive/(?:u/\d+/)?folders/([A-Za-z0-9_-]+)")
_GDRIVE_FILE_RE = re.compile(r"drive\.google\.com/file/d/([A-Za-z0-9_-]+)")
_GDOC_FILE_RE = re.compile(r"docs\.google\.com/document/d/([A-Za-z0-9_-]+)")
_YEAR_RE = re.compile(r"(?<!\d)(20(?:1\d|2\d|3\d))(?!\d)")


def _norm_ascii(text: str) -> str:
    s = unicodedata.normalize("NFD", (text or "").lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.replace("đ", "d")
    return re.sub(r"\s+", " ", s).strip()


def _slugify_filename(name: str, max_len: int = 90) -> str:
    """Chuẩn hóa tên file không dấu, an toàn trên Windows."""
    ascii_str = _norm_ascii(name)
    ascii_str = re.sub(r"[^a-z0-9]+", "_", ascii_str).strip("_")
    if len(ascii_str) > max_len:
        ascii_str = ascii_str[:max_len].rstrip("_")
    return ascii_str or "document"


def _encode_url_path(url: str) -> str:
    """Mã hóa dấu cách & ký tự Unicode trong URL tải trực tiếp của daotao.vku.udn.vn."""
    parsed = urlparse(url)
    encoded_path = quote(unquote(parsed.path), safe="/:@!$&'()*+,;=-._~")
    return parsed._replace(path=encoded_path).geturl()


def _infer_degree_level(text: str) -> str:
    norm = _norm_ascii(text)
    if any(k in norm for k in ("ky su", "kysu", " ks ", "_ks_", "- ks", "(ks", "ks 20")):
        return "Kỹ sư"
    if any(k in norm for k in ("cu nhan", "cunhan", " cn ", "_cn_", "- cn", "(cn", "cn 20")):
        return "Cử nhân"
    return "Chung"


def _extract_year(text: str) -> str:
    m = _YEAR_RE.search(text)
    return m.group(1) if m else ""


def _clean_major_folder_name(folder_name: str) -> str:
    cleaned = re.sub(r"^\s*ngành\s+", "", folder_name.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "Chung"


class VKUCrawler:
    """Bộ thu thập tài liệu chính thức từ cổng đào tạo VKU."""

    def __init__(
        self,
        delay_seconds: float = config.CRAWLER_DELAY_SECONDS,
        timeout: int = config.CRAWLER_TIMEOUT_SECONDS,
        raw_dir: Path = config.RAW_DIR,
        manifest_path: Path = config.CRAWL_MANIFEST_PATH,
    ) -> None:
        self.delay_seconds = max(0.5, delay_seconds)
        self.timeout = timeout
        self.raw_dir = Path(raw_dir)
        self.manifest_path = Path(manifest_path)

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": config.CRAWLER_USER_AGENT})
        self._last_request_ts = 0.0

    # --------------------------------------------------------------- polite IO
    def _polite_get(self, url: str, **kwargs: Any) -> requests.Response:
        elapsed = time.monotonic() - self._last_request_ts
        if self._last_request_ts > 0 and elapsed < self.delay_seconds:
            time.sleep(self.delay_seconds - elapsed)
        kwargs.setdefault("timeout", self.timeout)
        resp = self.session.get(url, **kwargs)
        self._last_request_ts = time.monotonic()
        return resp

    # --------------------------------------------------------------- discovery
    def discover_all(
        self,
        include_ctdt: bool = True,
        include_quy_che: bool = True,
    ) -> list[CrawledDocument]:
        """Quét toàn bộ tài liệu từ trang CTĐT và Quy chế - Quy định."""
        docs: list[CrawledDocument] = []
        if include_ctdt:
            docs.extend(self.discover_ctdt())
        if include_quy_che:
            docs.extend(self.discover_quy_che())
        return docs

    def discover_ctdt(self) -> list[CrawledDocument]:
        """Quét trang ``/ctdt`` để lấy mã ngành + duyệt thư mục Google Drive CTĐT."""
        logger.info("Đang khảo sát trang CTĐT: %s", config.VKU_CTDT_URL)
        resp = self._polite_get(config.VKU_CTDT_URL)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        # 1. Thu thập bảng ánh xạ major_norm -> major_code & link thư mục Google Drive
        major_codes: dict[str, str] = {}
        drive_folders: list[str] = []

        # Trích cặp (Mã ngành, Tên ngành) & link Google Drive CHỈ từ bảng CTĐT (bỏ qua navbar Sổ tay SV)
        for tr in soup.find_all("tr"):
            direct_tds = tr.find_all("td", recursive=False)
            if len(direct_tds) >= 3:
                code_txt = " ".join(direct_tds[1].get_text().split())
                name_txt = " ".join(direct_tds[2].get_text().split())
                if re.match(r"^7\d{6}[A-Z]*$", code_txt):
                    base_name = re.sub(r"\s*\([^)]*\)\s*", "", name_txt).strip()
                    major_codes.setdefault(_norm_ascii(base_name), code_txt)
                    major_codes[_norm_ascii(name_txt)] = code_txt
                    for a in tr.find_all("a", href=True):
                        m_folder = _GDRIVE_FOLDER_RE.search(a["href"])
                        if m_folder:
                            fid = m_folder.group(1)
                            if fid not in drive_folders:
                                drive_folders.append(fid)

        logger.info(
            "Trang /ctdt: phát hiện %d mã ngành và %d thư mục Google Drive gốc.",
            len(major_codes),
            len(drive_folders),
        )

        # Kiểm tra các file mồi có sẵn trong data/raw/ctdt để tái sử dụng không trùng lặp
        seed_map = self._detect_existing_ctdt_seeds()

        docs: list[CrawledDocument] = []
        seen_urls: set[str] = set()
        used_filenames: set[str] = set()

        for root_fid in drive_folders:
            self._walk_gdrive_folder(
                folder_id=root_fid,
                major_hint="Chung",
                major_codes=major_codes,
                seed_map=seed_map,
                docs=docs,
                seen_urls=seen_urls,
                used_filenames=used_filenames,
                depth=0,
                max_depth=3,
            )

        logger.info("CTĐT: tổng cộng phát hiện %d tài liệu.", len(docs))
        return docs

    def _walk_gdrive_folder(
        self,
        *,
        folder_id: str,
        major_hint: str,
        major_codes: dict[str, str],
        seed_map: dict[tuple[str, str, str], Path],
        docs: list[CrawledDocument],
        seen_urls: set[str],
        used_filenames: set[str],
        depth: int,
        max_depth: int,
    ) -> None:
        if depth > max_depth:
            return
        url = f"https://drive.google.com/embeddedfolderview?id={folder_id}#list"
        try:
            resp = self._polite_get(url)
            resp.raise_for_status()
        except Exception as exc:
            logger.warning("Không thể đọc thư mục Google Drive %s: %s", folder_id, exc)
            return

        soup = BeautifulSoup(resp.text, "html.parser")
        for entry in soup.select(".flip-entry"):
            a = entry.find("a", href=True)
            title_el = entry.select_one(".flip-entry-title")
            if not a or not title_el:
                continue
            entry_title = title_el.get_text(strip=True)
            href = a["href"]

            # Thư mục con -> duyệt đệ quy
            sub_folder = _GDRIVE_FOLDER_RE.search(href)
            if sub_folder:
                sub_fid = sub_folder.group(1)
                next_major = (
                    _clean_major_folder_name(entry_title)
                    if entry_title.lower().startswith("ngành")
                    else major_hint
                )
                self._walk_gdrive_folder(
                    folder_id=sub_fid,
                    major_hint=next_major,
                    major_codes=major_codes,
                    seed_map=seed_map,
                    docs=docs,
                    seen_urls=seen_urls,
                    used_filenames=used_filenames,
                    depth=depth + 1,
                    max_depth=max_depth,
                )
                continue

            # File trên Google Drive hoặc Google Docs
            file_match = _GDRIVE_FILE_RE.search(href)
            gdoc_match = _GDOC_FILE_RE.search(href)
            if not file_match and not gdoc_match:
                continue

            if file_match:
                file_id = file_match.group(1)
                source_url = f"https://drive.google.com/file/d/{file_id}/view"
                download_url = f"https://drive.google.com/uc?export=download&id={file_id}"
                ext = Path(entry_title).suffix.lower()
                if ext not in (".docx", ".pdf", ".doc"):
                    # Bỏ qua file không phải văn bản học vụ (ảnh, zip, excel...)
                    continue
            else:
                doc_id = gdoc_match.group(1)  # type: ignore[union-attr]
                source_url = f"https://docs.google.com/document/d/{doc_id}/edit"
                download_url = f"https://docs.google.com/document/d/{doc_id}/export?format=docx"
                ext = ".docx"

            if source_url in seen_urls:
                continue
            seen_urls.add(source_url)

            major = major_hint
            degree = _infer_degree_level(entry_title)
            year = _extract_year(entry_title)
            major_code = major_codes.get(_norm_ascii(major), "")

            # Khớp file mồi đã có sẵn (tránh tạo bản sao trùng với ctdt_ai_kysu_2024 / ctdt_it_kysu_2024)
            seed_key = (_norm_ascii(major), _norm_ascii(degree), year)
            if seed_key in seed_map and ext == ".docx":
                local_path = seed_map[seed_key]
            else:
                stem = _slugify_filename(f"{major}_{Path(entry_title).stem}" if major != "Chung" else Path(entry_title).stem)
                filename = f"{stem}{ext}"
                if filename in used_filenames:
                    filename = f"{stem}_{len(used_filenames)}{ext}"
                used_filenames.add(filename)
                local_path = self.raw_dir / "ctdt" / filename

            rel_raw = local_path.relative_to(config.PROJECT_ROOT).as_posix()
            status = "skipped_exists" if local_path.exists() else "discovered"
            title_clean = Path(entry_title).stem.strip()

            docs.append(
                CrawledDocument(
                    doc_type="ctdt",
                    title=title_clean,
                    major=major,
                    major_code=major_code,
                    degree_level=degree,
                    year=year,
                    source_url=source_url,
                    download_url=download_url,
                    local_raw_path=rel_raw,
                    processed_md_name=f"{local_path.stem}.md",
                    file_ext=ext,
                    status=status,
                )
            )

    def discover_quy_che(self) -> list[CrawledDocument]:
        """Quét trang ``/quyche-quydinh`` để lấy danh sách Quy chế - Quy định."""
        logger.info("Đang khảo sát trang Quy chế - Quy định: %s", config.VKU_QUYCHE_URL)
        resp = self._polite_get(config.VKU_QUYCHE_URL)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        existing_raw_by_norm: dict[str, Path] = {}
        qc_dir = self.raw_dir / "quy_che"
        if qc_dir.exists():
            for p in qc_dir.iterdir():
                if p.is_file():
                    existing_raw_by_norm[_norm_ascii(p.name)] = p

        docs: list[CrawledDocument] = []
        seen_urls: set[str] = set()
        used_filenames: set[str] = set()

        for tbl in soup.find_all("table"):
            for tr in tbl.find_all("tr"):
                tds = tr.find_all("td")
                if len(tds) < 4:
                    continue
                a = tr.find("a", href=True)
                if not a:
                    continue
                raw_href = a["href"].strip()
                full_url = urljoin(config.VKU_BASE_URL, raw_href)

                # Bỏ qua link điều hướng không phải tài liệu
                if full_url in seen_urls:
                    continue

                cols = [" ".join(td.get_text().split()) for td in tds]
                doc_number = cols[1] if len(cols) > 1 else ""
                title = cols[2] if len(cols) > 2 else ""
                date_str = cols[3] if len(cols) > 3 else ""
                year = _extract_year(date_str) or _extract_year(full_url)

                # Link thư mục Google Drive ngoài -> ghi nhận vào manifest nhưng không tải mù quáng
                if _GDRIVE_FOLDER_RE.search(full_url):
                    seen_urls.add(full_url)
                    docs.append(
                        CrawledDocument(
                            doc_type="quy_che",
                            title=title or doc_number or "Thư mục quy chế Google Drive",
                            doc_number=doc_number,
                            year=year,
                            source_url=full_url,
                            file_ext="folder",
                            status="external_folder",
                        )
                    )
                    continue

                parsed_url = urlparse(full_url)
                orig_name = Path(unquote(parsed_url.path)).name
                ext = Path(orig_name).suffix.lower()
                if ext not in (".pdf", ".docx", ".doc"):
                    continue

                seen_urls.add(full_url)
                download_url = _encode_url_path(full_url)

                # Khớp file mồi đã có sẵn (vd: 06092022 1130 qd...pdf, 28112018_228_QD...pdf)
                matched_existing = existing_raw_by_norm.get(_norm_ascii(orig_name))
                if matched_existing is not None:
                    local_path = matched_existing
                else:
                    stem = _slugify_filename(Path(orig_name).stem)
                    filename = f"{stem}{ext}"
                    if filename in used_filenames:
                        filename = f"{stem}_{len(used_filenames)}{ext}"
                    used_filenames.add(filename)
                    local_path = self.raw_dir / "quy_che" / filename

                rel_raw = local_path.relative_to(config.PROJECT_ROOT).as_posix()
                status = "skipped_exists" if local_path.exists() else "discovered"

                docs.append(
                    CrawledDocument(
                        doc_type="quy_che",
                        title=title or Path(orig_name).stem,
                        major="Chung",
                        degree_level="Chung",
                        year=year,
                        doc_number=doc_number,
                        source_url=download_url,
                        download_url=download_url,
                        local_raw_path=rel_raw,
                        processed_md_name=f"{local_path.stem}.md",
                        file_ext=ext,
                        status=status,
                    )
                )

        logger.info("Quy chế - Quy định: tổng cộng phát hiện %d tài liệu.", len(docs))
        return docs

    # ---------------------------------------------------------------- download
    def download_all(self, docs: list[CrawledDocument]) -> list[CrawledDocument]:
        """Tải về tất cả tài liệu còn thiếu (bỏ qua file đã tồn tại & thư mục ngoài)."""
        for doc in docs:
            if doc.status == "external_folder" or not doc.download_url or not doc.local_raw_path:
                continue

            target = config.PROJECT_ROOT / doc.local_raw_path
            if target.exists() and target.stat().st_size > 1024:
                doc.status = "skipped_exists"
                continue

            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                self._download_file(doc.download_url, target)
                doc.status = "downloaded"
                logger.info("[Tải xong] %s (%d KB)", target.name, target.stat().st_size // 1024)
            except Exception as exc:
                doc.status = "failed"
                doc.error = str(exc)
                logger.error("[Lỗi tải] %s (%s): %s", doc.title, doc.download_url, exc)
                if target.exists():
                    target.unlink(missing_ok=True)

        self.save_manifest(docs)
        return docs

    def _download_file(self, url: str, target: Path) -> None:
        resp = self._polite_get(url, stream=True, allow_redirects=True)
        resp.raise_for_status()

        # Xử lý trang xác nhận tải file lớn của Google Drive (nếu gặp HTML thay vì file)
        content_type = resp.headers.get("Content-Type", "").lower()
        if "text/html" in content_type and "drive.google.com" in url:
            html = resp.text
            confirm_match = re.search(r'name="confirm"\s+value="([^"]+)"', html)
            uuid_match = re.search(r'name="uuid"\s+value="([^"]+)"', html)
            id_match = re.search(r"id=([A-Za-z0-9_-]+)", url)
            if id_match:
                params: dict[str, str] = {"export": "download", "id": id_match.group(1)}
                if confirm_match:
                    params["confirm"] = confirm_match.group(1)
                else:
                    params["confirm"] = "t"
                if uuid_match:
                    params["uuid"] = uuid_match.group(1)
                resp = self._polite_get(
                    "https://drive.usercontent.google.com/download",
                    params=params,
                    stream=True,
                    allow_redirects=True,
                )
                resp.raise_for_status()
                if "text/html" in resp.headers.get("Content-Type", "").lower():
                    raise RuntimeError("Google Drive trả về trang HTML thay vì file tải về.")

        with target.open("wb") as fh:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    fh.write(chunk)

        if target.stat().st_size < 512:
            raise RuntimeError(f"File tải về quá nhỏ ({target.stat().st_size} bytes), nghi lỗi.")

    # ---------------------------------------------------------------- manifest
    def save_manifest(self, docs: list[CrawledDocument]) -> Path:
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        by_type: dict[str, int] = {}
        by_ext: dict[str, int] = {}
        by_status: dict[str, int] = {}
        for d in docs:
            by_type[d.doc_type] = by_type.get(d.doc_type, 0) + 1
            by_ext[d.file_ext or "unknown"] = by_ext.get(d.file_ext or "unknown", 0) + 1
            by_status[d.status] = by_status.get(d.status, 0) + 1

        payload = {
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "total": len(docs),
            "summary": {
                "by_doc_type": by_type,
                "by_file_ext": by_ext,
                "by_status": by_status,
            },
            "documents": [d.to_dict() for d in docs],
        }
        self.manifest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return self.manifest_path

    @classmethod
    def load_manifest(cls, path: Path = config.CRAWL_MANIFEST_PATH) -> list[CrawledDocument]:
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return [CrawledDocument.from_dict(item) for item in data.get("documents", [])]
        except Exception as exc:
            logger.warning("Không thể đọc crawl_manifest.json (%s).", exc)
            return []

    # ---------------------------------------------------------------- helpers
    def _detect_existing_ctdt_seeds(self) -> dict[tuple[str, str, str], Path]:
        """Nhận diện các file mồi CTĐT đã có sẵn trong ``data/raw/ctdt/`` để không tải trùng."""
        seeds: dict[tuple[str, str, str], Path] = {}
        ctdt_dir = self.raw_dir / "ctdt"
        if not ctdt_dir.exists():
            return seeds
        known_aliases = {
            "ctdt_ai_kysu_2024.docx": ("tri tue nhan tao", "ky su", "2024"),
            "ctdt_it_kysu_2024.docx": ("cong nghe thong tin", "ky su", "2024"),
        }
        for fname, key in known_aliases.items():
            p = ctdt_dir / fname
            if p.exists():
                seeds[key] = p
        return seeds

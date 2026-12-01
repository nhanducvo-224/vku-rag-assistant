"""Cấu hình tập trung cho toàn bộ hệ thống VKU RAG Assistant.

Mọi module khác chỉ đọc cấu hình từ đây — KHÔNG hardcode đường dẫn, tên model
hay tham số chunk rải rác trong code. Có thể ghi đè một số giá trị qua biến
môi trường (file ``.env``) để thử nghiệm mà không cần sửa code.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Đường dẫn
# ---------------------------------------------------------------------------
PROJECT_ROOT: Path = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

DATA_DIR: Path = PROJECT_ROOT / "data"
RAW_DIR: Path = DATA_DIR / "raw"
PROCESSED_DIR: Path = DATA_DIR / "processed"
CHROMA_DIR: Path = DATA_DIR / "chroma_db"
COURSES_DB_PATH: Path = DATA_DIR / "courses.db"
APP_DB_PATH: Path = DATA_DIR / "app.db"
DATABASE_URL: str = os.getenv("DATABASE_URL", f"sqlite:///{APP_DB_PATH.as_posix()}")
METADATA_CATALOG_PATH: Path = DATA_DIR / "metadata_catalog.json"
CRAWL_MANIFEST_PATH: Path = DATA_DIR / "crawl_manifest.json"

# ---------------------------------------------------------------------------
# Web Crawler (Chặng 5C)
# ---------------------------------------------------------------------------
VKU_BASE_URL: str = "https://daotao.vku.udn.vn"
VKU_CTDT_URL: str = f"{VKU_BASE_URL}/ctdt"
VKU_QUYCHE_URL: str = f"{VKU_BASE_URL}/quyche-quydinh"
CRAWLER_DELAY_SECONDS: float = float(os.getenv("CRAWLER_DELAY_SECONDS", "1.5"))
CRAWLER_TIMEOUT_SECONDS: int = int(os.getenv("CRAWLER_TIMEOUT_SECONDS", "30"))
CRAWLER_USER_AGENT: str = (
    "VKU-RAG-Assistant-Crawler/1.0 (Academic Research; +https://daotao.vku.udn.vn)"
)

# ---------------------------------------------------------------------------
# Xác thực JWT (Chặng 5B-App)
# ---------------------------------------------------------------------------
JWT_SECRET_KEY: str = os.getenv(
    "JWT_SECRET_KEY",
    "vku-rag-assistant-local-dev-secret-change-in-production-2026",
)
JWT_ALGORITHM: str = "HS256"
JWT_EXPIRE_MINUTES: int = int(os.getenv("JWT_EXPIRE_MINUTES", "10080"))  # 7 ngày

# Thư mục/tệp bị bỏ qua khi quét PROCESSED_DIR (cache OCR, file tạm...)
IGNORED_DIR_PREFIXES: tuple[str, ...] = (".", "_")
DOCUMENT_GLOB: str = "*.md"

# ---------------------------------------------------------------------------
# Loại tài liệu (suy ra từ thư mục con đầu tiên trong PROCESSED_DIR)
# ---------------------------------------------------------------------------
KNOWN_DOC_TYPES: tuple[str, ...] = ("ctdt", "quy_che", "thong_bao")
# Bí danh thư mục -> doc_type chuẩn (phục vụ dữ liệu crawl có tên thư mục khác)
DOC_TYPE_ALIASES: dict[str, str] = {
    "chuong_trinh_dao_tao": "ctdt",
    "ctdt": "ctdt",
    "quy_che": "quy_che",
    "quy_dinh": "quy_che",
    "quyche": "quy_che",
    "thong_bao": "thong_bao",
    "thongbao": "thong_bao",
    "notice": "thong_bao",
}
DEFAULT_DOC_TYPE: str = "thong_bao"

# ---------------------------------------------------------------------------
# Embedding (Gemini API qua SDK google-genai)
# ---------------------------------------------------------------------------
GEMINI_API_KEY_ENV: str = "GEMINI_API_KEY"
EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "gemini-embedding-001")
# None = dùng số chiều mặc định của model (3072). Đổi giá trị này cần chạy --reset.
EMBEDDING_DIMENSIONS: int | None = (
    int(os.environ["EMBEDDING_DIMENSIONS"]) if os.getenv("EMBEDDING_DIMENSIONS") else None
)
EMBED_BATCH_SIZE: int = int(os.getenv("EMBED_BATCH_SIZE", "16"))
EMBED_SLEEP_SECONDS: float = float(os.getenv("EMBED_SLEEP_SECONDS", "1.5"))
EMBED_MAX_RETRIES: int = 6
EMBED_BACKOFF_BASE_SECONDS: float = 5.0
EMBED_BACKOFF_MAX_SECONDS: float = 70.0
# Cấu hình riêng cho truy vấn thời gian thực (Chat): timeout nhanh, không chờ backoff lâu
EMBED_QUERY_TIMEOUT_MS: int = int(os.getenv("EMBED_QUERY_TIMEOUT_MS", "15000"))
EMBED_QUERY_MAX_RETRIES: int = int(os.getenv("EMBED_QUERY_MAX_RETRIES", "2"))
EMBED_QUERY_RETRY_DELAY_SECONDS: float = float(os.getenv("EMBED_QUERY_RETRY_DELAY_SECONDS", "0.8"))

# ---------------------------------------------------------------------------
# Vector store (ChromaDB) & Retrieval
# ---------------------------------------------------------------------------
COLLECTION_NAME: str = "vku_documents"
DISTANCE_METRIC: str = "cosine"
DEFAULT_TOP_K: int = int(os.getenv("DEFAULT_TOP_K", "6"))
RRF_K: int = 60

# ---------------------------------------------------------------------------
# LLM (Gemini API qua SDK google-genai, tự động fallback khi 429/503)
# ---------------------------------------------------------------------------
LLM_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
)
# Phân tầng model tốc độ cao cho các tác vụ phụ (QueryRewriter, CourseQueryService JSON)
FAST_LLM_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
)
LLM_REQUEST_TIMEOUT_MS: int = int(os.getenv("LLM_REQUEST_TIMEOUT_MS", "25000"))
LLM_MODEL_COOLDOWN_SECONDS: float = float(os.getenv("LLM_MODEL_COOLDOWN_SECONDS", "180"))
TEMPERATURE: float = float(os.getenv("LLM_TEMPERATURE", "0.1"))
SUMMARY_TEMPERATURE: float = float(os.getenv("SUMMARY_TEMPERATURE", "0.2"))
# Ngưỡng độ dài ký tự cho tóm tắt 1 lượt; vượt ngưỡng tự động chuyển Map-Reduce
SUMMARY_DIRECT_MAX_CHARS: int = int(os.getenv("SUMMARY_DIRECT_MAX_CHARS", "45000"))
SUMMARY_MAP_CHUNK_CHARS: int = int(os.getenv("SUMMARY_MAP_CHUNK_CHARS", "18000"))
SUMMARY_MAP_OVERLAP_CHARS: int = int(os.getenv("SUMMARY_MAP_OVERLAP_CHARS", "500"))

# ---------------------------------------------------------------------------
# Chunking (đơn vị: ký tự)
# ---------------------------------------------------------------------------
CHUNK_SIZE: int = int(os.getenv("CHUNK_SIZE", "1500"))
CHUNK_OVERLAP: int = int(os.getenv("CHUNK_OVERLAP", "200"))
# Chunk nhỏ hơn ngưỡng này sẽ được gộp với chunk kế tiếp (nếu cùng ngữ cảnh)
MIN_CHUNK_CHARS: int = 200
# Tăng phiên bản khi thay đổi logic chunking -> ép nạp lại mọi file ở lần chạy sau
CHUNKER_VERSION: str = "1.0.1"

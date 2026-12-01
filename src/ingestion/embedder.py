"""Đóng gói Gemini Embedding API qua SDK ``google-genai``.

Sử dụng model ``gemini-embedding-001`` (cấu hình tại ``src/config.py``):
    * ``embed_documents()`` — dùng ``task_type="RETRIEVAL_DOCUMENT"``, xử lý
      theo batch nhỏ (15–20 chunks/lần), có nghỉ giữa các batch và retry backoff
      khi gặp lỗi ``429`` (rate limit) hoặc ``503`` (quá tải).
    * ``embed_query()`` — dùng ``task_type="RETRIEVAL_QUERY"`` cho câu hỏi tìm kiếm.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Sequence

from google import genai
from google.genai import types

from src import config

logger = logging.getLogger(__name__)


class GeminiEmbedder:
    """Client tạo vector embedding từ Gemini API (SDK ``google-genai``).

    Args:
        api_key: Khóa API (mặc định đọc từ biến môi trường ``GEMINI_API_KEY``).
        model: Tên model embedding (mặc định ``config.EMBEDDING_MODEL``).
        dimensions: Số chiều vector đầu ra (``None`` = mặc định của model).
        batch_size: Số chunk mỗi lần gọi API.
        sleep_seconds: Thời gian nghỉ (giây) giữa các batch.
        max_retries: Số lần thử lại tối đa khi gặp lỗi 429/503.
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str = config.EMBEDDING_MODEL,
        dimensions: int | None = config.EMBEDDING_DIMENSIONS,
        batch_size: int = config.EMBED_BATCH_SIZE,
        sleep_seconds: float = config.EMBED_SLEEP_SECONDS,
        max_retries: int = config.EMBED_MAX_RETRIES,
    ) -> None:
        resolved_key = api_key or os.getenv(config.GEMINI_API_KEY_ENV)
        if not resolved_key:
            raise ValueError(
                f"Chưa tìm thấy biến môi trường {config.GEMINI_API_KEY_ENV} trong file .env."
            )
        self._client = genai.Client(api_key=resolved_key)
        # Client riêng cho luồng chat thời gian thực với timeout ngắn
        self._query_client = genai.Client(
            api_key=resolved_key,
            http_options=types.HttpOptions(timeout=config.EMBED_QUERY_TIMEOUT_MS),
        )
        self.model = model
        self.dimensions = dimensions
        self.batch_size = max(1, batch_size)
        self.sleep_seconds = max(0.0, sleep_seconds)
        self.max_retries = max(1, max_retries)

    # ------------------------------------------------------------------ public
    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Tạo embedding cho danh sách chunk tài liệu (``RETRIEVAL_DOCUMENT``)."""
        if not texts:
            return []

        all_vectors: list[list[float]] = []
        total = len(texts)
        for start in range(0, total, self.batch_size):
            batch = list(texts[start : start + self.batch_size])
            vectors = self._embed_batch_with_retry(batch, task_type="RETRIEVAL_DOCUMENT")
            all_vectors.extend(vectors)

            end = min(start + self.batch_size, total)
            logger.info("  Embedded %d/%d chunks...", end, total)
            if end < total and self.sleep_seconds > 0:
                time.sleep(self.sleep_seconds)

        return all_vectors

    def embed_query(self, query: str) -> list[float]:
        """Tạo embedding cho 1 câu hỏi truy vấn (``RETRIEVAL_QUERY``) tối ưu độ trễ cho Chat."""
        cleaned = query.strip()
        if not cleaned:
            raise ValueError("Câu truy vấn không được rỗng.")
        vectors = self._embed_batch_with_retry(
            [cleaned],
            task_type="RETRIEVAL_QUERY",
            realtime=True,
        )
        return vectors[0]

    # ---------------------------------------------------------------- internal
    def _build_config(self, task_type: str) -> types.EmbedContentConfig:
        kwargs: dict[str, object] = {"task_type": task_type}
        if self.dimensions is not None:
            kwargs["output_dimensionality"] = self.dimensions
        return types.EmbedContentConfig(**kwargs)

    @staticmethod
    def _is_retryable(exc: Exception) -> bool:
        msg = str(exc).lower()
        return any(
            token in msg
            for token in (
                "429",
                "503",
                "resource_exhausted",
                "rate limit",
                "quota",
                "overloaded",
                "unavailable",
                "timeout",
                "connection",
            )
        )

    def _embed_batch_with_retry(
        self,
        texts: list[str],
        task_type: str,
        realtime: bool = False,
    ) -> list[list[float]]:
        embed_cfg = self._build_config(task_type)
        client = self._query_client if realtime else self._client
        retries = config.EMBED_QUERY_MAX_RETRIES if realtime else self.max_retries
        last_error: Exception | None = None

        for attempt in range(1, retries + 1):
            try:
                response = client.models.embed_content(
                    model=self.model,
                    contents=texts,
                    config=embed_cfg,
                )
                embeddings = response.embeddings or []
                if len(embeddings) != len(texts):
                    raise RuntimeError(
                        f"API trả về {len(embeddings)} vector nhưng gửi {len(texts)} văn bản."
                    )
                return [list(item.values) for item in embeddings]

            except Exception as exc:
                last_error = exc
                if not self._is_retryable(exc) or attempt == retries:
                    raise

                if realtime:
                    delay = config.EMBED_QUERY_RETRY_DELAY_SECONDS
                else:
                    delay = min(
                        config.EMBED_BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)),
                        config.EMBED_BACKOFF_MAX_SECONDS,
                    )
                logger.warning(
                    "Lỗi tạm thời từ Gemini Embedding (%s). Thử lại lần %d/%d sau %.1fs...",
                    str(exc)[:120],
                    attempt,
                    retries,
                    delay,
                )
                time.sleep(delay)

        raise RuntimeError(f"Không thể tạo embedding sau {retries} lần thử.") from last_error

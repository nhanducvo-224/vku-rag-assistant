"""Tạo tiêu đề hội thoại tiếng Việt ngắn gọn (4–8 từ) bằng model tốc độ cao."""

from __future__ import annotations

import logging
import re

from src.db.repository import make_conversation_title
from src.rag.llm_client import GeminiLLMClient

logger = logging.getLogger(__name__)

DEFAULT_CONVERSATION_TITLE = "Cuộc trò chuyện mới"

_TITLE_SYSTEM_PROMPT = (
    "Tạo một tiêu đề tiếng Việt ngắn gọn dài 4 đến 8 từ tóm tắt chủ đề chính của đoạn hỏi đáp học vụ VKU sau. "
    "CHỈ trả về đúng tiêu đề, KHÔNG dùng dấu ngoặc kép, KHÔNG thêm tiền tố như 'Tiêu đề:', KHÔNG có dấu chấm ở cuối."
)


def generate_conversation_title(
    question: str,
    answer: str,
    fast_llm: GeminiLLMClient,
) -> str:
    """Sinh tiêu đề ngắn 4–8 từ cho cuộc hội thoại bằng ``FAST_LLM_MODELS`` (``thinking_budget=0``)."""
    q_clean = re.sub(r"\s+", " ", (question or "").strip())
    a_preview = re.sub(r"\s+", " ", (answer or "").strip())[:320]
    if not q_clean:
        return DEFAULT_CONVERSATION_TITLE

    user_prompt = f"Câu hỏi: {q_clean}\nTrả lời: {a_preview}\nTiêu đề (4-8 từ):"
    try:
        raw, _ = fast_llm.generate(
            system_prompt=_TITLE_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            temperature=0.2,
            max_output_tokens=40,
            thinking_budget=0,
        )
        title = raw.strip().splitlines()[0].strip()
        title = re.sub(r"^(?:tiêu\s*đề\s*[:\-]\s*)", "", title, flags=re.IGNORECASE).strip()
        title = title.strip("\"'`“”‘’*# ").rstrip(".!?:; ")
        title = re.sub(r"\s+", " ", title).strip()
        if 2 <= len(title) <= 90:
            return title
    except Exception as exc:
        logger.warning("Không thể sinh tiêu đề tự động (%s) -> dùng fallback.", exc)

    return make_conversation_title(q_clean, max_len=65)

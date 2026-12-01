"""QueryRewriter: Viết lại câu hỏi nối tiếp thành câu hỏi độc lập cho Multi-turn RAG.

Tối ưu quota & độ trễ:
    * Nếu ``history`` rỗng -> trả nguyên văn ngay (0 gọi LLM).
    * Nếu câu hỏi mới đã tự đầy đủ (chứa tên ngành/mã HP/tên quy chế và KHÔNG chứa
      đại từ quy chiếu mơ hồ như 'môn đó', 'ngành đó', 'nó', 'vậy còn'...) -> bỏ qua
      bước gọi LLM rewrite (0ms, 0 gọi API).
    * Khi cần rewrite -> dùng model tốc độ cao (``FAST_LLM_MODELS``) với ``thinking_budget=0``.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any

from src.rag.llm_client import GeminiLLMClient

logger = logging.getLogger(__name__)

_AMBIGUOUS_REF_RE = re.compile(
    r"\b(?:mon\s+do|mon\s+nay|nganh\s+do|nganh\s+nay|nganh\s+kia|quy\s+dinh\s+do|"
    r"no|vay\s+con|the\s+con|con\s+nganh|con\s+mon|ky\s+sau|ki\s+sau|ky\s+tiep|"
    r"them|tuong\s+tu|nhu\s+vay|o\s+tren|truong\s+hop\s+do)\b"
)
_SELF_CONTAINED_HINT_RE = re.compile(
    r"\b(?:[A-Z]{2,5}[-]?\d{3,4})\b|"
    r"(?:tri\s+tue\s+nhan\s+tao|cong\s+nghe\s+thong\s+tin|an\s+toan\s+thong\s+tin|"
    r"cong\s+nghe\s+tai\s+chinh|marketing|quan\s+tri\s+kinh\s+doanh|cong\s+nghe\s+truyen\s+thong|"
    r"ky\s+thuat\s+may\s+tinh|vi\s+mach|quy\s+che\s+thi|dinh\s+chi\s+thi|chuan\s+dau\s+ra|"
    r"cntt|ttnt|attt|fintech)",
    re.IGNORECASE,
)

_SYSTEM_PROMPT = """Bạn là bộ viết lại câu hỏi cho trợ lý học vụ VKU.
Dựa vào LỊCH SỬ gần nhất và CÂU HỎI MỚI, hãy viết lại CÂU HỎI MỚI thành MỘT câu hỏi tiếng Việt độc lập, đầy đủ ngành/môn/quy chế.
QUY TẮC:
1. Chỉ trả về DUY NHẤT câu hỏi đã viết lại (1 dòng, không giải thích).
2. Thay đại từ mơ hồ ("môn đó", "ngành đó", "nó", "thế còn"...) bằng đúng thực thể từ lịch sử.
3. Nếu câu mới đã rõ ý hoặc đổi chủ đề khác -> giữ nguyên câu mới.
4. Nếu câu mới là chào hỏi, xã giao, cảm ơn hoặc lời nhắc ngắn không mang ý hỏi tiếp (vd: "hi bạn", "chào ad", "ok cảm ơn") -> giữ nguyên câu mới, TUYỆT ĐỐI KHÔNG lấy lại câu hỏi cũ ở trên."""


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text.lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", s.replace("đ", "d")).strip()


class QueryRewriter:
    """Chuyển câu hỏi phụ thuộc ngữ cảnh (multi-turn) thành câu hỏi độc lập."""

    def __init__(self, llm_client: GeminiLLMClient) -> None:
        self.llm = llm_client

    @staticmethod
    def _is_already_standalone(question: str) -> bool:
        folded = _fold(question)
        if _AMBIGUOUS_REF_RE.search(folded):
            return False
        return bool(_SELF_CONTAINED_HINT_RE.search(question) or _SELF_CONTAINED_HINT_RE.search(folded))

    @staticmethod
    def _filter_complete_turns(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Loại bỏ các tin nhắn ``user`` mồ côi (không có tin nhắn ``assistant`` theo sau)."""
        valid = [
            m
            for m in history
            if isinstance(m, dict) and str(m.get("content") or "").strip()
        ]
        cleaned: list[dict[str, Any]] = []
        i = 0
        n = len(valid)
        while i < n:
            msg = valid[i]
            if msg.get("role") == "user":
                if i + 1 < n and valid[i + 1].get("role") == "assistant":
                    cleaned.append(msg)
                    cleaned.append(valid[i + 1])
                    i += 2
                    continue
                # Bỏ qua tin nhắn user mồ côi (chưa có lời đáp từ assistant)
                i += 1
                continue
            cleaned.append(msg)
            i += 1
        return cleaned

    def rewrite(
        self,
        question: str,
        history: list[dict[str, Any]] | None = None,
        max_history_messages: int = 6,
    ) -> str:
        """Viết lại ``question`` dựa trên ``history`` (bỏ qua LLM nếu rỗng, mồ côi hoặc đã tự đầy đủ)."""
        cleaned_q = (question or "").strip()
        if not cleaned_q:
            return cleaned_q

        valid_history = self._filter_complete_turns(history or [])
        if not valid_history:
            return cleaned_q

        if self._is_already_standalone(cleaned_q):
            logger.info("QueryRewriter: câu hỏi đã tự đầy đủ -> bỏ qua rewrite.")
            return cleaned_q

        recent = valid_history[-max_history_messages:]
        history_lines: list[str] = []
        for msg in recent:
            role_label = "Người dùng" if msg.get("role") == "user" else "Trợ lý"
            content = str(msg.get("content") or "").strip()
            if len(content) > 500:
                content = content[:500].rstrip() + "…"
            history_lines.append(f"{role_label}: {content}")

        user_prompt = (
            "LỊCH SỬ GẦN NHẤT:\n"
            + "\n".join(history_lines)
            + f"\n\nCÂU HỎI MỚI:\n{cleaned_q}\n\nCâu hỏi độc lập:"
        )

        try:
            rewritten, _ = self.llm.generate(
                system_prompt=_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                temperature=0.0,
                thinking_budget=0,
            )
            result = rewritten.strip().strip('"').strip("'")
            if result:
                logger.info("QueryRewriter: '%s' -> '%s'", cleaned_q, result)
                return result
        except Exception as exc:
            logger.warning("QueryRewriter gặp lỗi (%s) -> giữ nguyên câu hỏi gốc.", exc)

        return cleaned_q

"""Client đóng gói Google GenAI SDK với xoay vòng model dự phòng + Cooldown Circuit Breaker.

Tối ưu cho luồng Chat thời gian thực:
    * Đặt HTTP timeout hợp lý (``config.LLM_REQUEST_TIMEOUT_MS``) để không bao giờ treo màn hình.
    * Cooldown Circuit Breaker dùng chung trong RAM (``_MODEL_COOLDOWN_UNTIL``): model nào
      vừa gặp ``429``/``503``/timeout sẽ tự động tạm nghỉ 180 giây để các request kế tiếp
      đi thẳng vào model đang khỏe.
    * Khi gặp lỗi tạm thời, nghỉ tối đa ``0.5s`` rồi chuyển ngay sang model kế tiếp.
    * Hỗ trợ ``thinking_budget`` (vd: ``0``) cho các tác vụ phụ tốc độ cao.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Iterator, Sequence

from google import genai
from google.genai import types

from src import config

logger = logging.getLogger(__name__)

# Trạng thái circuit breaker dùng chung trong RAM giữa main LLM và fast LLM
_STATE_LOCK = threading.Lock()
_MODEL_COOLDOWN_UNTIL: dict[str, float] = {}
_DISABLED_MODELS: set[str] = set()


class GeminiLLMClient:
    """Wrapper gọi Gemini LLM qua ``google-genai`` có tự động fallback & cooldown."""

    def __init__(
        self,
        api_key: str | None = None,
        models: Sequence[str] = config.LLM_FALLBACK_MODELS,
        max_rounds: int = 1,
        round_backoff_seconds: float = 0.5,
        timeout_ms: int = config.LLM_REQUEST_TIMEOUT_MS,
        cooldown_seconds: float = config.LLM_MODEL_COOLDOWN_SECONDS,
    ) -> None:
        resolved_key = api_key or os.getenv(config.GEMINI_API_KEY_ENV)
        if not resolved_key:
            raise ValueError(
                f"Chưa tìm thấy biến môi trường {config.GEMINI_API_KEY_ENV} trong file .env."
            )
        self._client = genai.Client(
            api_key=resolved_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )
        self._models: list[str] = [m.strip() for m in models if m and m.strip()]
        if not self._models:
            raise ValueError("Danh sách LLM models không được rỗng.")
        self._max_rounds = max(1, max_rounds)
        self._round_backoff_seconds = max(0.0, round_backoff_seconds)
        self._cooldown_seconds = max(10.0, cooldown_seconds)
        self.last_model_used: str = ""

    # ------------------------------------------------------------------ public
    @property
    def active_models(self) -> list[str]:
        """Danh sách model khả dụng: ưu tiên model đang khỏe (không trong cooldown)."""
        now = time.monotonic()
        healthy: list[str] = []
        cooling: list[tuple[float, str]] = []
        with _STATE_LOCK:
            for m in self._models:
                if m in _DISABLED_MODELS:
                    continue
                until = _MODEL_COOLDOWN_UNTIL.get(m, 0.0)
                if until <= now:
                    healthy.append(m)
                else:
                    cooling.append((until, m))
        if healthy:
            return healthy
        # Nếu toàn bộ model đều đang trong cooldown, thử lại từ model sắp hết cooldown nhất
        cooling.sort(key=lambda pair: pair[0])
        return [m for _, m in cooling]

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = config.TEMPERATURE,
        max_output_tokens: int | None = None,
        response_mime_type: str | None = None,
        thinking_budget: int | None = None,
    ) -> tuple[str, str]:
        """Sinh câu trả lời đầy đủ -> ``(answer_text, model_used)``."""
        gen_cfg = self._build_config(
            system_prompt,
            temperature,
            max_output_tokens,
            response_mime_type=response_mime_type,
            thinking_budget=thinking_budget,
        )
        fallback_no_think_cfg = (
            self._build_config(
                system_prompt,
                temperature,
                max_output_tokens,
                response_mime_type=response_mime_type,
                thinking_budget=None,
            )
            if thinking_budget is not None
            else None
        )
        last_error: Exception | None = None

        for round_idx in range(1, self._max_rounds + 1):
            candidates = self.active_models
            if not candidates:
                break

            for model_name in candidates:
                try:
                    response = self._client.models.generate_content(
                        model=model_name,
                        contents=user_prompt,
                        config=gen_cfg,
                    )
                    text = (response.text or "").strip()
                    if not text:
                        raise RuntimeError(f"Model '{model_name}' trả về nội dung rỗng.")
                    self.last_model_used = model_name
                    return text, model_name
                except Exception as exc:
                    # Nếu model không hỗ trợ thinking_budget=0 -> thử lại ngay không truyền thinking_config
                    if fallback_no_think_cfg is not None and self._is_thinking_unsupported(exc):
                        try:
                            response = self._client.models.generate_content(
                                model=model_name,
                                contents=user_prompt,
                                config=fallback_no_think_cfg,
                            )
                            text = (response.text or "").strip()
                            if text:
                                self.last_model_used = model_name
                                return text, model_name
                        except Exception as exc2:
                            exc = exc2
                    last_error = exc
                    self._handle_error(model_name, exc)

            if round_idx < self._max_rounds and self.active_models and self._round_backoff_seconds > 0:
                time.sleep(self._round_backoff_seconds)

        raise RuntimeError(
            f"Không thể gọi bất kỳ model Gemini nào trong danh sách fallback: {self._models}"
        ) from last_error

    def generate_stream(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = config.TEMPERATURE,
        max_output_tokens: int | None = None,
    ) -> Iterator[str]:
        """Sinh câu trả lời dạng streaming (xoay model tức thì khi gặp 429/503 trước token đầu)."""
        gen_cfg = self._build_config(system_prompt, temperature, max_output_tokens)
        last_error: Exception | None = None

        for round_idx in range(1, self._max_rounds + 1):
            candidates = self.active_models
            if not candidates:
                break

            for model_name in candidates:
                yielded_any = False
                try:
                    stream = self._client.models.generate_content_stream(
                        model=model_name,
                        contents=user_prompt,
                        config=gen_cfg,
                    )
                    for chunk in stream:
                        piece = getattr(chunk, "text", None)
                        if piece:
                            if not yielded_any:
                                self.last_model_used = model_name
                                yielded_any = True
                            yield piece
                    if yielded_any:
                        return
                    raise RuntimeError(f"Model '{model_name}' stream kết thúc nhưng không có nội dung.")
                except Exception as exc:
                    last_error = exc
                    if yielded_any:
                        raise
                    self._handle_error(model_name, exc)

            if round_idx < self._max_rounds and self.active_models and self._round_backoff_seconds > 0:
                time.sleep(self._round_backoff_seconds)

        raise RuntimeError(
            f"Không thể stream từ bất kỳ model Gemini nào trong danh sách fallback: {self._models}"
        ) from last_error

    # ---------------------------------------------------------------- internal
    @staticmethod
    def _build_config(
        system_prompt: str,
        temperature: float,
        max_output_tokens: int | None,
        response_mime_type: str | None = None,
        thinking_budget: int | None = None,
    ) -> types.GenerateContentConfig:
        kwargs: dict[str, object] = {
            "system_instruction": system_prompt,
            "temperature": temperature,
        }
        if max_output_tokens is not None:
            kwargs["max_output_tokens"] = max_output_tokens
        if response_mime_type:
            kwargs["response_mime_type"] = response_mime_type
        if thinking_budget is not None and hasattr(types, "ThinkingConfig"):
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=thinking_budget)
        return types.GenerateContentConfig(**kwargs)

    @staticmethod
    def _is_thinking_unsupported(exc: Exception) -> bool:
        msg = str(exc).lower()
        return ("400" in msg and "invalid_argument" in msg) or (
            "thinking" in msg and ("400" in msg or "invalid" in msg or "not supported" in msg)
        )

    @staticmethod
    def _is_auth_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        return any(
            token in msg
            for token in (
                "401",
                "403",
                "unauthenticated",
                "permission_denied",
                "api_key_invalid",
                "invalid api key",
            )
        )

    @staticmethod
    def _is_not_found_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        return any(token in msg for token in ("404", "not_found", "is not found", "not supported for"))

    @staticmethod
    def _is_fallback_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        return any(
            token in msg
            for token in (
                "429",
                "503",
                "500",
                "resource_exhausted",
                "rate limit",
                "quota",
                "overloaded",
                "unavailable",
                "timeout",
                "timed out",
                "connection",
                "internal",
            )
        )

    def _handle_error(self, model_name: str, exc: Exception) -> None:
        if self._is_auth_error(exc):
            logger.error("Lỗi xác thực API key khi gọi '%s': dừng ngay.", model_name)
            raise exc

        if self._is_not_found_error(exc):
            with _STATE_LOCK:
                _DISABLED_MODELS.add(model_name)
            logger.warning("Model '%s' trả về 404/không khả dụng -> loại khỏi danh sách fallback.", model_name)
            return

        if self._is_fallback_error(exc):
            with _STATE_LOCK:
                _MODEL_COOLDOWN_UNTIL[model_name] = time.monotonic() + self._cooldown_seconds
            logger.warning(
                "Model '%s' gặp lỗi tạm thời (%s) -> đặt cooldown %.0fs & xoay ngay sang model kế tiếp.",
                model_name,
                str(exc)[:110],
                self._cooldown_seconds,
            )
            time.sleep(0.5)
            return

        logger.warning("Lỗi không mong đợi ở model '%s' (%s) -> thử model kế tiếp.", model_name, str(exc)[:110])

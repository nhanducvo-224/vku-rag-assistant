"""GenerationManager: Quản lý tác vụ sinh câu trả lời chạy nền độc lập với kết nối SSE.

Đảm bảo:
    * Khi user đã đăng nhập đóng tab / mất mạng giữa chừng, tác vụ nền VẪN chạy tiếp
      cho đến khi hoàn tất, lưu đủ tin nhắn ``assistant`` (kèm citations) và cập nhật
      tiêu đề thông minh vào ``data/app.db``.
    * Khi user chủ động bấm nút Dừng (``POST /api/chat/stop/{job_id}``), tác vụ nền
      dừng ngay: lưu phần chữ hợp lệ đã sinh được, hoặc xóa tin nhắn ``user`` mồ côi
      nếu chưa sinh được chữ nào.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from src.db import repository as repo
from src.db.database import SessionLocal
from src.rag.engine import VKURAGEngine, is_chitchat_query
from src.rag.title_generator import DEFAULT_CONVERSATION_TITLE, generate_conversation_title

logger = logging.getLogger(__name__)


def format_sse_event(event: str, payload: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@dataclass
class GenerationJob:
    job_id: str
    conversation_id: str
    user_id: int
    user_message_id: int
    user_message_text: str
    initial_title: str
    events: list[tuple[str, Any]] = field(default_factory=list)
    done: bool = False
    finished_at: float = 0.0
    stop_event: threading.Event = field(default_factory=threading.Event)
    cond: threading.Condition = field(default_factory=threading.Condition)

    def push(self, event: str, payload: Any) -> None:
        with self.cond:
            self.events.append((event, payload))
            self.cond.notify_all()

    def mark_done(self) -> None:
        with self.cond:
            self.done = True
            self.finished_at = time.monotonic()
            self.cond.notify_all()


class GenerationManager:
    """Quản lý toàn bộ tác vụ sinh câu trả lời nền đang chạy trong RAM."""

    def __init__(self, retention_seconds: float = 120.0) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, GenerationJob] = {}
        self._active_by_conv: dict[str, str] = {}
        self._retention_seconds = retention_seconds

    def is_conversation_generating(self, conversation_id: str) -> bool:
        with self._lock:
            job_id = self._active_by_conv.get(conversation_id)
            if not job_id:
                return False
            job = self._jobs.get(job_id)
            return bool(job and not job.done)

    def stop_job(self, job_id: str, user_id: int) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.user_id != user_id:
                return False
            job.stop_event.set()
            return True

    def start_job(
        self,
        *,
        engine: VKURAGEngine,
        conversation_id: str,
        conversation_title: str,
        user_id: int,
        user_message_id: int,
        user_message_text: str,
        start_stream_fn: Callable[[], tuple[dict[str, Any], Iterator[str]]],
        build_citations_fn: Callable[[dict[str, Any]], list[dict[str, Any]]],
    ) -> GenerationJob:
        """Khởi chạy tác vụ sinh câu trả lời trong thread nền độc lập với vòng đời HTTP."""
        self._prune_expired()
        job_id = str(uuid.uuid4())
        job = GenerationJob(
            job_id=job_id,
            conversation_id=conversation_id,
            user_id=user_id,
            user_message_id=user_message_id,
            user_message_text=user_message_text,
            initial_title=conversation_title,
        )
        with self._lock:
            self._jobs[job_id] = job
            self._active_by_conv[conversation_id] = job_id

        worker = threading.Thread(
            target=self._run_worker,
            args=(job, engine, start_stream_fn, build_citations_fn),
            name=f"gen-job-{job_id[:8]}",
            daemon=True,
        )
        worker.start()
        return job

    def stream_job_events(self, job: GenerationJob) -> Iterator[str]:
        """Đọc dần các event SSE từ bộ đệm của ``job``. Nếu client ngắt kết nối, job vẫn chạy tiếp."""
        cursor = 0
        while True:
            with job.cond:
                while cursor >= len(job.events) and not job.done:
                    job.cond.wait(timeout=0.25)
                batch = job.events[cursor:]
                cursor = len(job.events)
                is_done = job.done

            for ev, payload in batch:
                yield format_sse_event(ev, payload)

            if is_done and cursor >= len(job.events):
                break

    # ---------------------------------------------------------------- internal
    def _run_worker(
        self,
        job: GenerationJob,
        engine: VKURAGEngine,
        start_stream_fn: Callable[[], tuple[dict[str, Any], Iterator[str]]],
        build_citations_fn: Callable[[dict[str, Any]], list[dict[str, Any]]],
    ) -> None:
        collected_tokens: list[str] = []
        resolved_mode = "qa"
        model_used = ""
        meta_info: dict[str, Any] = {}

        try:
            meta_info, token_stream = start_stream_fn()
            resolved_mode = str(meta_info.get("mode", "qa"))
            it = iter(token_stream)

            first_token = None
            if not job.stop_event.is_set():
                first_token = next(it, None)

            model_used = engine.llm.last_model_used or ""
            job.push(
                "meta",
                {
                    "mode": resolved_mode,
                    "audience": meta_info.get("audience", "sinh_vien"),
                    "model_used": model_used,
                    "conversation_id": job.conversation_id,
                    "conversation_title": job.initial_title,
                    "job_id": job.job_id,
                },
            )

            if first_token is not None and not job.stop_event.is_set():
                collected_tokens.append(first_token)
                job.push("token", {"text": first_token})

            for token in it:
                if job.stop_event.is_set():
                    break
                if token:
                    collected_tokens.append(token)
                    job.push("token", {"text": token})

            final_text = "".join(collected_tokens).strip()
            final_model = engine.llm.last_model_used or model_used
            citations = build_citations_fn(meta_info) if final_text else []

            if final_text:
                with SessionLocal() as db:
                    repo.add_message(
                        db=db,
                        conversation_id=job.conversation_id,
                        role="assistant",
                        content=final_text,
                        mode=resolved_mode,
                        model_used=final_model,
                        citations=citations,
                    )

                # Tự động sinh tiêu đề ngắn 4-8 từ nếu tiêu đề đang là mặc định & câu hỏi thực chất
                if (
                    job.initial_title == DEFAULT_CONVERSATION_TITLE
                    and not is_chitchat_query(job.user_message_text)
                    and not job.stop_event.is_set()
                ):
                    new_title = generate_conversation_title(
                        question=job.user_message_text,
                        answer=final_text,
                        fast_llm=engine.fast_llm,
                    )
                    with SessionLocal() as db:
                        repo.rename_user_conversation(
                            db=db,
                            conversation_id=job.conversation_id,
                            user_id=job.user_id,
                            new_title=new_title,
                        )
                    job.push(
                        "title",
                        {
                            "conversation_id": job.conversation_id,
                            "title": new_title,
                        },
                    )
            else:
                # Chưa sinh được chữ nào (bấm Dừng sớm hoặc rỗng) -> dọn tin nhắn user mồ côi
                self._cleanup_orphan_user_message(job.user_message_id)

            job.push("citations", citations)
            job.push(
                "done",
                {
                    "mode": resolved_mode,
                    "model_used": final_model,
                    "conversation_id": job.conversation_id,
                    "job_id": job.job_id,
                    "stopped": job.stop_event.is_set(),
                },
            )
        except Exception as exc:
            logger.exception("Lỗi trong tác vụ nền %s: %s", job.job_id, exc)
            if not "".join(collected_tokens).strip():
                self._cleanup_orphan_user_message(job.user_message_id)
            job.push("error", {"message": str(exc)})
        finally:
            job.mark_done()
            with self._lock:
                if self._active_by_conv.get(job.conversation_id) == job.job_id:
                    del self._active_by_conv[job.conversation_id]

    @staticmethod
    def _cleanup_orphan_user_message(message_id: int) -> None:
        try:
            with SessionLocal() as db:
                repo.delete_message_by_id(db, message_id)
        except Exception as exc:
            logger.warning("Không thể dọn tin nhắn user mồ côi id=%s: %s", message_id, exc)

    def _prune_expired(self) -> None:
        now = time.monotonic()
        with self._lock:
            expired = [
                jid
                for jid, job in self._jobs.items()
                if job.done and (now - job.finished_at) > self._retention_seconds
            ]
            for jid in expired:
                del self._jobs[jid]


# Singleton toàn cục cho FastAPI app
generation_manager = GenerationManager()

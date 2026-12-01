"""Định nghĩa toàn bộ REST & SSE endpoints cho VKU RAG Assistant."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from src import config
from src.api.auth import get_current_user, get_optional_current_user
from src.api.dependencies import get_engine, reload_engine
from src.api.generation_manager import generation_manager
from src.api.schemas import (
    CatalogResponse,
    ChatRequest,
    ChatResponse,
    CitationSchema,
    DocumentItemSchema,
    HealthResponse,
    HistoryMessageSchema,
    ReloadResponse,
    SummaryRequest,
)
from src.db import repository as repo
from src.db.database import SessionLocal, get_db
from src.db.models import Conversation, User
from src.ingestion.metadata import MetadataCatalog
from src.rag.engine import VKURAGEngine, is_chitchat_query
from src.rag.models import Citation, RetrievedChunk
from src.rag.prompts import build_citation_from_metadata
from src.rag.title_generator import DEFAULT_CONVERSATION_TITLE, generate_conversation_title

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["vku-rag"])


# --------------------------------------------------------------------- helpers
def _sse_format(event: str, payload: Any) -> str:
    data_str = json.dumps(payload, ensure_ascii=False)
    return f"event: {event}\ndata: {data_str}\n\n"


def _read_doc_preview(source_file: str, engine: VKURAGEngine, max_chars: int = 1600) -> str:
    """Đọc đoạn mở đầu của tài liệu sạch để làm snippet khi ở chế độ tóm tắt."""
    doc = engine.summarizer.find_document(source_file)
    if not doc:
        return ""
    file_path = config.PROCESSED_DIR / doc["source_path"]
    if not file_path.exists():
        return ""
    try:
        text = file_path.read_text(encoding="utf-8").strip()
        if len(text) > max_chars:
            return text[:max_chars].rstrip() + "\n..."
        return text
    except Exception:
        return ""


def _build_citation_schemas(
    citations: list[Citation],
    chunks: list[RetrievedChunk],
    engine: VKURAGEngine,
) -> list[CitationSchema]:
    """Gắn nguyên văn ``snippet`` từ chunk gốc vào từng trích dẫn."""
    snippet_by_label: dict[str, list[str]] = {}
    for chunk in chunks:
        cit = build_citation_from_metadata(chunk.metadata)
        snippet_by_label.setdefault(cit.label, []).append(chunk.text.strip())

    result: list[CitationSchema] = []
    for cit in citations:
        matched_snippets = snippet_by_label.get(cit.label, [])
        if matched_snippets:
            snippet = "\n\n---\n\n".join(matched_snippets)
        else:
            snippet = _read_doc_preview(cit.source_file, engine)

        result.append(
            CitationSchema(
                source_file=cit.source_file,
                title=cit.title,
                doc_type=cit.doc_type,
                year=cit.year,
                doc_number=cit.doc_number,
                major=cit.major,
                section=cit.location,
                page=cit.page_range,
                label=cit.label,
                snippet=snippet,
                source_url=cit.source_url,
            )
        )
    return result


def _prepare_conversation_and_history(
    *,
    current_user: User | None,
    db: Session,
    conversation_id: str | None,
    user_message: str,
    audience: str,
    guest_history: list[HistoryMessageSchema] | None = None,
    defer_user_save: bool = False,
) -> tuple[Conversation | None, list[dict[str, str]]]:
    """Chuẩn bị ``(conversation, history)`` phân tách rõ giữa User đã đăng nhập và Khách (Guest).

    * Khi ``defer_user_save=True`` (luồng SSE streaming): KHÔNG lưu tin nhắn ``user`` ngay
      trước khi stream để tránh để lại tin nhắn ``user`` mồ côi nếu client ngắt kết nối sớm;
      cặp ``(user, assistant)`` sẽ chỉ được lưu cùng lúc khi stream sinh được nội dung hợp lệ.
    """
    if current_user is None:
        history = [
            {"role": h.role, "content": h.content}
            for h in (guest_history or [])[-6:]
            if h.content.strip()
        ]
        return None, history

    if conversation_id:
        conv = repo.get_user_conversation(db, conversation_id, current_user.id)
        if conv is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Không tìm thấy cuộc trò chuyện hoặc bạn không có quyền truy cập.",
            )
        history = repo.get_recent_history(db, conv.id, limit=6)
    else:
        conv = repo.create_conversation(
            db=db,
            user_id=current_user.id,
            title=DEFAULT_CONVERSATION_TITLE,
            audience=audience,
        )
        history = []

    if not defer_user_save:
        repo.add_message(db=db, conversation_id=conv.id, role="user", content=user_message)
    return conv, history


def _save_turn_messages_safe(
    *,
    conversation_id: str | None,
    user_message: str | None,
    assistant_content: str,
    mode: str,
    model_used: str,
    citations: list[CitationSchema],
) -> None:
    """Lưu cặp tin nhắn ``(user, assistant)`` vào ``data/app.db`` khi stream có nội dung hợp lệ."""
    if not conversation_id or not assistant_content.strip():
        return
    try:
        with SessionLocal() as save_db:
            if user_message and user_message.strip():
                repo.add_message(
                    db=save_db,
                    conversation_id=conversation_id,
                    role="user",
                    content=user_message,
                )
            repo.add_message(
                db=save_db,
                conversation_id=conversation_id,
                role="assistant",
                content=assistant_content,
                mode=mode,
                model_used=model_used,
                citations=[c.model_dump() for c in citations],
            )
    except Exception as exc:
        logger.exception("Không thể lưu cặp tin nhắn vào app.db: %s", exc)


def _stream_sse_response(
    engine: VKURAGEngine,
    meta_info: dict[str, Any],
    token_stream: Iterator[str],
    conversation: Conversation | None = None,
    pending_user_message: str | None = None,
) -> StreamingResponse:
    """Chuyển đổi ``(meta_info, token_stream)`` thành luồng SSE chuẩn và chỉ lưu DB khi có nội dung."""
    conv_id = conversation.id if conversation else None
    conv_title = conversation.title if conversation else None

    def event_generator() -> Iterator[str]:
        collected_tokens: list[str] = []
        resolved_mode = str(meta_info.get("mode", "qa"))
        final_model = ""
        saved_citations: list[CitationSchema] = []
        saved = False

        try:
            it = iter(token_stream)
            first_token = next(it, None)
            model_used = engine.llm.last_model_used or ""
            final_model = model_used

            meta_payload: dict[str, Any] = {
                "mode": resolved_mode,
                "audience": meta_info.get("audience", "sinh_vien"),
                "model_used": model_used,
            }
            if conv_id:
                meta_payload["conversation_id"] = conv_id
                meta_payload["conversation_title"] = conv_title

            yield _sse_format("meta", meta_payload)

            if first_token is not None:
                collected_tokens.append(first_token)
                yield _sse_format("token", {"text": first_token})

            for token in it:
                if token:
                    collected_tokens.append(token)
                    yield _sse_format("token", {"text": token})

            saved_citations = _build_citation_schemas(
                citations=meta_info.get("citations") or [],
                chunks=meta_info.get("retrieved_chunks") or [],
                engine=engine,
            )
            final_model = engine.llm.last_model_used or model_used

            if conv_id and "".join(collected_tokens).strip():
                _save_turn_messages_safe(
                    conversation_id=conv_id,
                    user_message=pending_user_message,
                    assistant_content="".join(collected_tokens),
                    mode=resolved_mode,
                    model_used=final_model,
                    citations=saved_citations,
                )
                saved = True

            yield _sse_format("citations", [c.model_dump() for c in saved_citations])
            done_payload: dict[str, Any] = {
                "mode": resolved_mode,
                "model_used": final_model,
            }
            if conv_id:
                done_payload["conversation_id"] = conv_id
                done_payload["conversation_title"] = conv_title
            yield _sse_format("done", done_payload)
        except GeneratorExit:
            # Client bấm Dừng / ngắt kết nối giữa chừng: chỉ lưu nếu đã sinh được nội dung hợp lệ
            if conv_id and not saved and "".join(collected_tokens).strip():
                _save_turn_messages_safe(
                    conversation_id=conv_id,
                    user_message=pending_user_message,
                    assistant_content="".join(collected_tokens),
                    mode=resolved_mode,
                    model_used=engine.llm.last_model_used or final_model,
                    citations=saved_citations,
                )
            raise
        except Exception as exc:
            logger.exception("Lỗi trong quá trình streaming SSE: %s", exc)
            yield _sse_format("error", {"message": str(exc)})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ------------------------------------------------------------------- endpoints
@router.get("/health", response_model=HealthResponse)
def health_check(engine: VKURAGEngine = Depends(get_engine)) -> HealthResponse:
    """Kiểm tra trạng thái hoạt động của server, số lượng chunks và tài liệu."""
    total_chunks = engine.vector_store.count()
    total_docs = len(engine.list_documents())
    return HealthResponse(
        status="ok",
        total_chunks=total_chunks,
        total_documents=total_docs,
        collection=config.COLLECTION_NAME,
    )


@router.get("/documents", response_model=CatalogResponse)
def list_documents() -> CatalogResponse:
    """Đọc động danh sách tài liệu & bộ lọc từ ``data/metadata_catalog.json``."""
    catalog = MetadataCatalog(config.METADATA_CATALOG_PATH)
    items: list[DocumentItemSchema] = []
    doc_types_set: set[str] = set()
    majors_set: set[str] = set()
    years_set: set[str] = set()

    for source_file, entry in catalog.documents.items():
        doc_type = str(entry.get("doc_type") or "").strip()
        major = str(entry.get("major") or "").strip()
        year = str(entry.get("year") or "").strip()

        if doc_type:
            doc_types_set.add(doc_type)
        if major and major.lower() != "chung":
            majors_set.add(major)
        if year:
            years_set.add(year)

        items.append(
            DocumentItemSchema(
                source_file=str(entry.get("source_file") or source_file),
                source_path=str(entry.get("source_path") or source_file),
                doc_type=doc_type,
                title=str(entry.get("title") or source_file),
                major=major,
                degree_level=str(entry.get("degree_level") or ""),
                year=year,
                year_type=str(entry.get("year_type") or ""),
                doc_number=str(entry.get("doc_number") or ""),
                major_code=str(entry.get("major_code") or ""),
                source_url=str(entry.get("source_url") or ""),
                chunk_count=int(entry.get("chunk_count") or 0),
            )
        )

    items.sort(key=lambda d: (d.doc_type, -(int(d.year) if d.year.isdigit() else 0), d.title))

    return CatalogResponse(
        total=len(items),
        documents=items,
        doc_types=sorted(doc_types_set),
        majors=sorted(majors_set),
        years=sorted(years_set, reverse=True),
    )


@router.post("/chat", response_model=ChatResponse)
def chat(
    req: ChatRequest,
    engine: VKURAGEngine = Depends(get_engine),
    current_user: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> ChatResponse:
    """Trả lời câu hỏi hoặc tóm tắt dạng JSON đầy đủ kèm trích dẫn & snippet."""
    conv, history = _prepare_conversation_and_history(
        current_user=current_user,
        db=db,
        conversation_id=req.conversation_id,
        user_message=req.query,
        audience=req.audience,
        guest_history=req.history,
    )
    filters = req.filters.to_clean_dict() if req.filters else None
    try:
        res = engine.ask(
            query=req.query,
            mode=req.mode,
            audience=req.audience,
            filters=filters,
            top_k=req.top_k,
            target_doc=req.target_doc,
            history=history,
        )
    except Exception as exc:
        logger.exception("Lỗi xử lý /api/chat: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    citations = _build_citation_schemas(res.citations, res.retrieved_chunks, engine)
    if conv is not None:
        repo.add_message(
            db=db,
            conversation_id=conv.id,
            role="assistant",
            content=res.answer,
            mode=res.mode,
            model_used=res.model_used,
            citations=[c.model_dump() for c in citations],
        )

    return ChatResponse(
        answer=res.answer,
        mode=res.mode,
        audience=res.audience,
        model_used=res.model_used,
        citations=citations,
        conversation_id=conv.id if conv else None,
        conversation_title=conv.title if conv else None,
    )


@router.post("/chat/stream")
def chat_stream(
    req: ChatRequest,
    engine: VKURAGEngine = Depends(get_engine),
    current_user: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Streaming SSE: User đã đăng nhập chạy nền độc lập qua ``GenerationManager``, Guest giữ nguyên không ghi DB."""
    logger.info(
        "[REQ] POST /api/chat/stream received | user=%s | conv=%s | q=%r",
        current_user.email if current_user else "guest",
        req.conversation_id or "new",
        req.query[:80],
    )
    filters = req.filters.to_clean_dict() if req.filters else None

    # Chế độ khách (Guest): không ghi vào data/app.db
    if current_user is None:
        guest_history = [
            {"role": h.role, "content": h.content}
            for h in (req.history or [])[-6:]
            if h.content.strip()
        ]
        meta_info, token_stream = engine.ask_stream(
            query=req.query,
            mode=req.mode,
            audience=req.audience,
            filters=filters,
            top_k=req.top_k,
            target_doc=req.target_doc,
            history=guest_history,
        )
        return _stream_sse_response(engine, meta_info, token_stream, conversation=None)

    # User đã đăng nhập: lưu tin nhắn user ngay và chạy tác vụ sinh câu trả lời nền độc lập
    conv, history = _prepare_conversation_and_history(
        current_user=current_user,
        db=db,
        conversation_id=req.conversation_id,
        user_message=req.query,
        audience=req.audience,
        defer_user_save=True,
    )
    assert conv is not None
    user_msg = repo.add_message(db=db, conversation_id=conv.id, role="user", content=req.query)

    job = generation_manager.start_job(
        engine=engine,
        conversation_id=conv.id,
        conversation_title=conv.title,
        user_id=current_user.id,
        user_message_id=user_msg.id,
        user_message_text=req.query,
        start_stream_fn=lambda: engine.ask_stream(
            query=req.query,
            mode=req.mode,
            audience=req.audience,
            filters=filters,
            top_k=req.top_k,
            target_doc=req.target_doc,
            history=history,
        ),
        build_citations_fn=lambda m: [
            c.model_dump()
            for c in _build_citation_schemas(
                citations=m.get("citations") or [],
                chunks=m.get("retrieved_chunks") or [],
                engine=engine,
            )
        ],
    )
    return StreamingResponse(
        generation_manager.stream_job_events(job),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/chat/stop/{job_id}")
def stop_chat_generation(
    job_id: str,
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Dừng chủ động một tác vụ sinh câu trả lời nền của user đang đăng nhập."""
    stopped = generation_manager.stop_job(job_id, current_user.id)
    return {"status": "stopping" if stopped else "not_found", "job_id": job_id}


@router.post("/summary", response_model=ChatResponse)
def summarize_document(
    req: SummaryRequest,
    engine: VKURAGEngine = Depends(get_engine),
    current_user: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
):
    """Tóm tắt trực tiếp một tài liệu theo ``source_file`` / ``major`` / ``target``."""
    target = (req.source_file or req.major or req.target or "").strip()
    if not target:
        raise HTTPException(
            status_code=400,
            detail="Cần cung cấp ít nhất một trong các trường: source_file, major hoặc target.",
        )

    user_req = req.user_request.strip() or f"Tóm tắt tài liệu {target}"
    conv, _ = _prepare_conversation_and_history(
        current_user=current_user,
        db=db,
        conversation_id=req.conversation_id,
        user_message=user_req,
        audience=req.audience,
        defer_user_save=req.stream,
    )

    if req.stream:
        if current_user is None:
            try:
                meta_info, token_stream = engine.summarizer.summarize_stream(
                    target=target,
                    audience=req.audience,
                    user_request=user_req,
                )
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return _stream_sse_response(engine, meta_info, token_stream, conversation=None)

        assert conv is not None
        user_msg = repo.add_message(db=db, conversation_id=conv.id, role="user", content=user_req)
        job = generation_manager.start_job(
            engine=engine,
            conversation_id=conv.id,
            conversation_title=conv.title,
            user_id=current_user.id,
            user_message_id=user_msg.id,
            user_message_text=user_req,
            start_stream_fn=lambda: engine.summarizer.summarize_stream(
                target=target,
                audience=req.audience,
                user_request=user_req,
            ),
            build_citations_fn=lambda m: [
                c.model_dump()
                for c in _build_citation_schemas(
                    citations=m.get("citations") or [],
                    chunks=m.get("retrieved_chunks") or [],
                    engine=engine,
                )
            ],
        )
        return StreamingResponse(
            generation_manager.stream_job_events(job),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    try:
        res = engine.summarizer.summarize(
            target=target,
            audience=req.audience,
            user_request=user_req,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Lỗi xử lý /api/summary: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    citations = _build_citation_schemas(res.citations, res.retrieved_chunks, engine)
    if conv is not None:
        repo.add_message(
            db=db,
            conversation_id=conv.id,
            role="assistant",
            content=res.answer,
            mode=res.mode,
            model_used=res.model_used,
            citations=[c.model_dump() for c in citations],
        )

    return ChatResponse(
        answer=res.answer,
        mode=res.mode,
        audience=res.audience,
        model_used=res.model_used,
        citations=citations,
        conversation_id=conv.id if conv else None,
        conversation_title=conv.title if conv else None,
    )


@router.post("/admin/reload", response_model=ReloadResponse)
def admin_reload() -> ReloadResponse:
    """Làm mới chỉ mục BM25, courses.db cache và metadata catalog không cần khởi động lại server."""
    total_chunks, total_docs = reload_engine()
    return ReloadResponse(
        status="reloaded",
        total_chunks=total_chunks,
        total_documents=total_docs,
    )

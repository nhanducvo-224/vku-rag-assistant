"""Nhóm API quản lý lịch sử cuộc trò chuyện (yêu cầu đăng nhập JWT)."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from src.api.auth import get_current_user
from src.api.generation_manager import generation_manager
from src.api.schemas import (
    CitationSchema,
    ConversationDetailResponse,
    ConversationItemSchema,
    MessageItemSchema,
    RenameConversationRequest,
)
from src.db import repository as repo
from src.db.database import get_db
from src.db.models import User

history_router = APIRouter(prefix="/api/conversations", tags=["conversations"])


def _ensure_utc(dt: datetime) -> datetime:
    """Đảm bảo datetime đọc từ SQLite luôn có tzinfo=UTC để JSON có hậu tố +00:00/Z."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@history_router.get("", response_model=list[ConversationItemSchema])
def list_conversations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ConversationItemSchema]:
    """Lấy danh sách cuộc trò chuyện của user đang đăng nhập (mới nhất lên đầu)."""
    convs = repo.list_user_conversations(db, current_user.id)
    return [
        ConversationItemSchema(
            id=c.id,
            title=c.title,
            audience=c.audience,
            created_at=_ensure_utc(c.created_at),
            updated_at=_ensure_utc(c.updated_at),
        )
        for c in convs
    ]


@history_router.get("/{conversation_id}", response_model=ConversationDetailResponse)
def get_conversation_detail(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationDetailResponse:
    """Lấy toàn bộ tin nhắn + citations + trạng thái ``is_generating`` của 1 cuộc trò chuyện."""
    conv = repo.get_user_conversation(db, conversation_id, current_user.id)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy cuộc trò chuyện.",
        )

    messages = repo.get_conversation_messages(db, conv.id)
    parsed_messages: list[MessageItemSchema] = []
    for m in messages:
        raw_cits = repo.parse_citations_json(m.citations_json)
        citations = [CitationSchema(**c) for c in raw_cits if isinstance(c, dict)]
        parsed_messages.append(
            MessageItemSchema(
                id=m.id,
                role="user" if m.role == "user" else "assistant",
                content=m.content,
                mode=m.mode,
                model_used=m.model_used,
                citations=citations,
                created_at=_ensure_utc(m.created_at),
            )
        )

    return ConversationDetailResponse(
        id=conv.id,
        title=conv.title,
        audience=conv.audience,
        created_at=_ensure_utc(conv.created_at),
        updated_at=_ensure_utc(conv.updated_at),
        is_generating=generation_manager.is_conversation_generating(conv.id),
        messages=parsed_messages,
    )


@history_router.patch("/{conversation_id}", response_model=ConversationItemSchema)
def rename_conversation(
    conversation_id: str,
    req: RenameConversationRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationItemSchema:
    """Đổi tiêu đề cuộc trò chuyện thuộc sở hữu user."""
    conv = repo.rename_user_conversation(db, conversation_id, current_user.id, req.title)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy cuộc trò chuyện.",
        )
    return ConversationItemSchema(
        id=conv.id,
        title=conv.title,
        audience=conv.audience,
        created_at=_ensure_utc(conv.created_at),
        updated_at=_ensure_utc(conv.updated_at),
    )


@history_router.delete("/{conversation_id}")
def delete_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Xóa cuộc trò chuyện và toàn bộ tin nhắn liên quan."""
    deleted = repo.delete_user_conversation(db, conversation_id, current_user.id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy cuộc trò chuyện.",
        )
    return {"status": "deleted", "id": conversation_id}

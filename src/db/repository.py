"""Repository đóng gói toàn bộ thao tác CRUD cho User, Conversation và Message."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.db.models import Conversation, Message, User


def make_conversation_title(first_query: str, max_len: int = 80) -> str:
    """Tạo tiêu đề ngắn gọn từ câu hỏi đầu tiên (tối đa ~80 ký tự)."""
    cleaned = re.sub(r"\s+", " ", (first_query or "").strip())
    if not cleaned:
        return "Cuộc trò chuyện mới"
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"


# ----------------------------------------------------------------------- Users
def get_user_by_id(db: Session, user_id: int) -> User | None:
    return db.get(User, user_id)


def get_user_by_email(db: Session, email: str) -> User | None:
    stmt = select(User).where(User.email == email.strip().lower())
    return db.execute(stmt).scalar_one_or_none()


def create_user(
    db: Session,
    email: str,
    password_hash: str,
    full_name: str,
    default_audience: str = "sinh_vien",
) -> User:
    user = User(
        email=email.strip().lower(),
        password_hash=password_hash,
        full_name=full_name.strip(),
        default_audience=default_audience,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# --------------------------------------------------------------- Conversations
def create_conversation(
    db: Session,
    user_id: int,
    title: str,
    audience: str = "sinh_vien",
) -> Conversation:
    conv = Conversation(
        user_id=user_id,
        title=make_conversation_title(title),
        audience=audience,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


def list_user_conversations(db: Session, user_id: int, limit: int = 100) -> list[Conversation]:
    stmt = (
        select(Conversation)
        .where(Conversation.user_id == user_id)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    )
    return list(db.execute(stmt).scalars().all())


def get_user_conversation(db: Session, conversation_id: str, user_id: int) -> Conversation | None:
    """Chỉ trả về cuộc trò chuyện nếu đúng ``user_id`` sở hữu."""
    stmt = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.user_id == user_id,
    )
    return db.execute(stmt).scalar_one_or_none()


def rename_user_conversation(
    db: Session,
    conversation_id: str,
    user_id: int,
    new_title: str,
) -> Conversation | None:
    conv = get_user_conversation(db, conversation_id, user_id)
    if conv is None:
        return None
    conv.title = make_conversation_title(new_title)
    conv.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(conv)
    return conv


def delete_user_conversation(db: Session, conversation_id: str, user_id: int) -> bool:
    conv = get_user_conversation(db, conversation_id, user_id)
    if conv is None:
        return False
    db.delete(conv)
    db.commit()
    return True


# -------------------------------------------------------------------- Messages
def add_message(
    db: Session,
    conversation_id: str,
    role: str,
    content: str,
    mode: str = "",
    model_used: str = "",
    citations: list[dict[str, Any]] | None = None,
) -> Message:
    msg = Message(
        conversation_id=conversation_id,
        role=role,
        content=content,
        mode=mode,
        model_used=model_used,
        citations_json=json.dumps(citations or [], ensure_ascii=False),
    )
    db.add(msg)
    # Cập nhật mốc updated_at của cuộc trò chuyện
    conv = db.get(Conversation, conversation_id)
    if conv is not None:
        conv.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(msg)
    return msg


def delete_message_by_id(db: Session, message_id: int) -> bool:
    """Xóa một tin nhắn theo ``id`` (dùng để dọn tin nhắn user mồ côi khi bấm Dừng sớm)."""
    msg = db.get(Message, message_id)
    if msg is None:
        return False
    db.delete(msg)
    db.commit()
    return True


def get_conversation_messages(db: Session, conversation_id: str) -> list[Message]:
    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.id.asc())
    )
    return list(db.execute(stmt).scalars().all())


def get_recent_history(db: Session, conversation_id: str, limit: int = 6) -> list[dict[str, str]]:
    """Lấy tối đa ``limit`` tin nhắn gần nhất theo đúng thứ tự thời gian cho Multi-turn RAG."""
    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.id.desc())
        .limit(limit)
    )
    rows = list(db.execute(stmt).scalars().all())
    rows.reverse()
    return [{"role": m.role, "content": m.content} for m in rows]


def parse_citations_json(raw_json: str) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(raw_json or "[]")
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []

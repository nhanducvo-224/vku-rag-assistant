"""Pydantic schemas cho Backend API của VKU RAG Assistant."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from src import config


class ChatFiltersSchema(BaseModel):
    doc_type: str | None = None
    major: str | None = None
    year: str | None = None
    source_file: str | None = None

    def to_clean_dict(self) -> dict[str, str] | None:
        raw = {
            "doc_type": self.doc_type,
            "major": self.major,
            "year": self.year,
            "source_file": self.source_file,
        }
        cleaned = {k: v.strip() for k, v in raw.items() if v and v.strip()}
        return cleaned or None


class HistoryMessageSchema(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    query: str = Field(..., min_length=1, description="Câu hỏi hoặc yêu cầu từ người dùng")
    mode: Literal["auto", "qa", "summary"] = "auto"
    audience: Literal["sinh_vien", "hoc_sinh_12"] = "sinh_vien"
    filters: ChatFiltersSchema | None = None
    top_k: int = Field(default=config.DEFAULT_TOP_K, ge=1, le=20)
    target_doc: str | None = None
    conversation_id: str | None = Field(
        default=None,
        description="ID cuộc trò chuyện (chỉ áp dụng cho user đã đăng nhập)",
    )
    history: list[HistoryMessageSchema] | None = Field(
        default=None,
        description="Tối đa 6 tin nhắn gần nhất do khách (Guest) gửi lên để hỗ trợ Multi-turn RAG",
    )


class SummaryRequest(BaseModel):
    source_file: str | None = Field(default=None, description="Tên file nguồn trong catalog")
    major: str | None = Field(default=None, description="Tên ngành cần tóm tắt CTĐT")
    target: str | None = Field(default=None, description="Từ khóa/tên tài liệu bất kỳ")
    audience: Literal["sinh_vien", "hoc_sinh_12"] = "sinh_vien"
    user_request: str = ""
    stream: bool = False
    conversation_id: str | None = None


class CitationSchema(BaseModel):
    source_file: str
    title: str
    doc_type: str = ""
    year: str = ""
    doc_number: str = ""
    major: str = ""
    section: str = ""
    page: str = ""
    label: str = ""
    snippet: str = ""
    source_url: str = ""


class ChatResponse(BaseModel):
    answer: str
    mode: Literal["qa", "summary"]
    audience: str
    model_used: str = ""
    citations: list[CitationSchema] = Field(default_factory=list)
    conversation_id: str | None = None
    conversation_title: str | None = None


class DocumentItemSchema(BaseModel):
    source_file: str
    source_path: str
    doc_type: str = ""
    title: str
    major: str = ""
    degree_level: str = ""
    year: str = ""
    year_type: str = ""
    doc_number: str = ""
    major_code: str = ""
    source_url: str = ""
    chunk_count: int = 0


class CatalogResponse(BaseModel):
    total: int
    documents: list[DocumentItemSchema]
    doc_types: list[str]
    majors: list[str]
    years: list[str]


class HealthResponse(BaseModel):
    status: str
    total_chunks: int
    total_documents: int
    collection: str


class ReloadResponse(BaseModel):
    status: str
    total_chunks: int
    total_documents: int


# ------------------------------------------------------------------------ Auth
class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6, max_length=128)
    full_name: str = Field(..., min_length=1, max_length=120)
    default_audience: Literal["sinh_vien", "hoc_sinh_12"] = "sinh_vien"


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class UserResponse(BaseModel):
    id: int
    email: str
    full_name: str
    default_audience: str
    created_at: datetime


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


# --------------------------------------------------------------- Conversations
class ConversationItemSchema(BaseModel):
    id: str
    title: str
    audience: str
    created_at: datetime
    updated_at: datetime


class MessageItemSchema(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    content: str
    mode: str = ""
    model_used: str = ""
    citations: list[CitationSchema] = Field(default_factory=list)
    created_at: datetime


class ConversationDetailResponse(BaseModel):
    id: str
    title: str
    audience: str
    created_at: datetime
    updated_at: datetime
    is_generating: bool = False
    messages: list[MessageItemSchema]


class RenameConversationRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)

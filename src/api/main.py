"""Điểm vào ứng dụng FastAPI cho VKU RAG Assistant."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.auth_routes import auth_router
from src.api.dependencies import get_engine
from src.api.history_routes import history_router
from src.api.routes import router
from src.db.database import init_db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Khởi tạo sẵn ``data/app.db`` và singleton ``VKURAGEngine`` khi server khởi chạy."""
    init_db()
    get_engine()
    yield


app = FastAPI(
    title="VKU RAG Assistant API",
    description="Hệ thống hỏi đáp & tóm tắt tài liệu học vụ Trường ĐH CNTT & TT Việt - Hàn (VKU).",
    version="1.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(history_router)
app.include_router(router)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "service": "VKU RAG Assistant API",
        "docs": "/docs",
        "health": "/api/health",
    }

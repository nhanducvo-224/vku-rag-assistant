"""Nhóm API xác thực người dùng (Register / Login / Me)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from src.api.auth import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from src.api.schemas import AuthResponse, LoginRequest, RegisterRequest, UserResponse
from src.db import repository as repo
from src.db.database import get_db
from src.db.models import User

auth_router = APIRouter(prefix="/api/auth", tags=["auth"])


def _to_user_response(user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        default_audience=user.default_audience,
        created_at=user.created_at,
    )


@auth_router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(req: RegisterRequest, db: Session = Depends(get_db)) -> AuthResponse:
    """Đăng ký tài khoản mới và trả về JWT Bearer token."""
    existing = repo.get_user_by_email(db, req.email)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email này đã được đăng ký. Vui lòng đăng nhập hoặc dùng email khác.",
        )

    user = repo.create_user(
        db=db,
        email=req.email,
        password_hash=hash_password(req.password),
        full_name=req.full_name,
        default_audience=req.default_audience,
    )
    token = create_access_token(user.id, user.email)
    return AuthResponse(access_token=token, user=_to_user_response(user))


@auth_router.post("/login", response_model=AuthResponse)
def login(req: LoginRequest, db: Session = Depends(get_db)) -> AuthResponse:
    """Đăng nhập bằng email & mật khẩu, trả về JWT Bearer token."""
    user = repo.get_user_by_email(db, req.email)
    if user is None or not verify_password(req.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email hoặc mật khẩu không chính xác.",
        )

    token = create_access_token(user.id, user.email)
    return AuthResponse(access_token=token, user=_to_user_response(user))


@auth_router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)) -> UserResponse:
    """Lấy thông tin tài khoản hiện đang đăng nhập."""
    return _to_user_response(current_user)

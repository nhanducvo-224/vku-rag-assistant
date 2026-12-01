"""Kiểm thử tự động Chặng 5B-App: Auth (JWT), History CRUD, Guest Mode, Multi-turn RAG & tách biệt DB.

Chạy:
    .\\venv\\Scripts\\python.exe -m src.scripts.test_app_5b
"""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from src import config  # noqa: E402
from src.api.main import app  # noqa: E402
from src.db.database import SessionLocal  # noqa: E402
from src.db.models import User  # noqa: E402


def _parse_sse_stream(raw_text: str) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    tokens: list[str] = []
    citations: list[dict[str, Any]] = []
    done: dict[str, Any] = {}
    errors: list[str] = []

    for block in raw_text.split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if not data_lines:
            continue
        payload = json.loads("\n".join(data_lines))
        if event_name == "meta":
            meta = payload
        elif event_name == "token":
            tokens.append(payload.get("text", ""))
        elif event_name == "citations":
            citations = payload if isinstance(payload, list) else []
        elif event_name == "done":
            done = payload
        elif event_name == "error":
            errors.append(str(payload))

    return {
        "meta": meta,
        "answer": "".join(tokens),
        "citations": citations,
        "done": done,
        "errors": errors,
    }


def _count_app_db_rows() -> tuple[int, int]:
    with sqlite3.connect(str(config.APP_DB_PATH)) as conn:
        conv_cnt = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        msg_cnt = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        return int(conv_cnt), int(msg_cnt)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(name)s | %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("chromadb").setLevel(logging.WARNING)

    test_email = f"test_5b_{uuid.uuid4().hex[:8]}@vku.udn.vn"
    test_password = "vku_password_123"
    results: list[tuple[str, bool, str]] = []

    with TestClient(app) as client:
        # 1. Auth: Register -> Login -> Me
        reg_resp = client.post(
            "/api/auth/register",
            json={
                "email": test_email,
                "password": test_password,
                "full_name": "Sinh viên Test 5B",
                "default_audience": "sinh_vien",
            },
        )
        assert reg_resp.status_code == 201, f"Register failed: {reg_resp.text}"

        login_resp = client.post(
            "/api/auth/login",
            json={"email": test_email, "password": test_password},
        )
        assert login_resp.status_code == 200, f"Login failed: {login_resp.text}"
        token = login_resp.json()["access_token"]
        auth_headers = {"Authorization": f"Bearer {token}"}

        me_resp = client.get("/api/auth/me", headers=auth_headers)
        assert me_resp.status_code == 200 and me_resp.json()["email"] == test_email
        results.append(("Auth (Register / Login / Me)", True, f"user={test_email}"))

        # 2. Multi-turn RAG Turn 1 (Authenticated)
        q1 = "Môn Học máy ngành Công nghệ thông tin học kỳ mấy?"
        r1 = client.post(
            "/api/chat/stream",
            headers=auth_headers,
            json={"query": q1, "audience": "sinh_vien"},
        )
        assert r1.status_code == 200, f"Turn 1 failed: {r1.text}"
        sse1 = _parse_sse_stream(r1.text)
        assert not sse1["errors"], f"Turn 1 SSE error: {sse1['errors']}"
        conv_id = sse1["meta"].get("conversation_id")
        assert conv_id, f"Missing conversation_id in Turn 1 meta: {sse1['meta']}"
        turn1_ok = "6" in sse1["answer"]
        results.append(
            (
                "Multi-turn Turn 1 (HK của Học máy CNTT)",
                turn1_ok,
                f"conv_id={conv_id[:8]}... | citations={len(sse1['citations'])}",
            )
        )
        print("\n--- TURN 1 ANSWER ---\n" + sse1["answer"][:500])

        # 3. Multi-turn RAG Turn 2 (Follow-up pronoun "Môn đó")
        q2 = "Môn đó cần học trước môn nào?"
        r2 = client.post(
            "/api/chat/stream",
            headers=auth_headers,
            json={"query": q2, "audience": "sinh_vien", "conversation_id": conv_id},
        )
        assert r2.status_code == 200, f"Turn 2 failed: {r2.text}"
        sse2 = _parse_sse_stream(r2.text)
        assert not sse2["errors"], f"Turn 2 SSE error: {sse2['errors']}"
        turn2_ok = "ai2004" in sse2["answer"].lower()
        results.append(
            (
                "Multi-turn Turn 2 ('Môn đó cần học trước môn nào?')",
                turn2_ok,
                "Tìm thấy AI2004 (Trí tuệ nhân tạo)" if turn2_ok else "Không thấy AI2004",
            )
        )
        print("\n--- TURN 2 ANSWER ---\n" + sse2["answer"][:500])

        # 4. History CRUD: List -> Detail (4 messages + citations) -> Rename -> Delete
        list_resp = client.get("/api/conversations", headers=auth_headers)
        assert list_resp.status_code == 200
        conv_ids = [c["id"] for c in list_resp.json()]
        assert conv_id in conv_ids

        detail_resp = client.get(f"/api/conversations/{conv_id}", headers=auth_headers)
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        msgs = detail["messages"]
        has_4_msgs = len(msgs) == 4
        assistant_has_cits = all(len(m["citations"]) > 0 for m in msgs if m["role"] == "assistant")

        patch_resp = client.patch(
            f"/api/conversations/{conv_id}",
            headers=auth_headers,
            json={"title": "Hỏi đáp môn Học máy CNTT"},
        )
        assert patch_resp.status_code == 200 and patch_resp.json()["title"] == "Hỏi đáp môn Học máy CNTT"

        del_resp = client.delete(f"/api/conversations/{conv_id}", headers=auth_headers)
        assert del_resp.status_code == 200
        after_del = client.get(f"/api/conversations/{conv_id}", headers=auth_headers)
        assert after_del.status_code == 404

        results.append(
            (
                "History CRUD (List / Detail 4 msgs+cits / Rename / Delete)",
                has_4_msgs and assistant_has_cits,
                f"messages={len(msgs)}, assistant_has_citations={assistant_has_cits}",
            )
        )

        # 5. Guest Mode (no token -> must succeed & write 0 rows to app.db)
        before_convs, before_msgs = _count_app_db_rows()
        guest_resp = client.post(
            "/api/chat/stream",
            json={
                "query": "Đi thi trễ 20 phút có được vào phòng thi không?",
                "audience": "sinh_vien",
            },
        )
        assert guest_resp.status_code == 200, f"Guest chat failed: {guest_resp.text}"
        sse_guest = _parse_sse_stream(guest_resp.text)
        assert not sse_guest["errors"]
        after_convs, after_msgs = _count_app_db_rows()
        guest_ok = (
            sse_guest["meta"].get("conversation_id") is None
            and before_convs == after_convs
            and before_msgs == after_msgs
            and len(sse_guest["answer"]) > 20
        )
        results.append(
            (
                "Guest Mode (không token, 0 ghi vào app.db)",
                guest_ok,
                f"app.db before=({before_convs},{before_msgs}) after=({after_convs},{after_msgs})",
            )
        )

        # 6. DB Isolation: data/app.db vs data/courses.db
        app_exists = config.APP_DB_PATH.exists()
        courses_exists = config.COURSES_DB_PATH.exists()
        different_paths = config.APP_DB_PATH.resolve() != config.COURSES_DB_PATH.resolve()
        with sqlite3.connect(str(config.COURSES_DB_PATH)) as cconn:
            courses_cnt = cconn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
        iso_ok = app_exists and courses_exists and different_paths and courses_cnt > 0
        results.append(
            (
                "Tách biệt DB (data/app.db vs data/courses.db)",
                iso_ok,
                f"app.db={app_exists}, courses.db={courses_exists} ({courses_cnt} học phần)",
            )
        )

    # Dọn user test tạm khỏi data/app.db
    with SessionLocal() as db:
        u = db.query(User).filter(User.email == test_email).first()
        if u is not None:
            db.delete(u)
            db.commit()

    print("\n" + "=" * 80)
    print("KẾT QUẢ KIỂM THỬ CHẶNG 5B-APP:")
    passed = 0
    for name, ok, info in results:
        if ok:
            passed += 1
        print(f"  [{'PASS' if ok else 'FAIL'}] {name} — {info}")
    print("=" * 80)
    print(f"TỔNG KẾT: {passed}/{len(results)} PASS")
    if passed != len(results):
        sys.exit(1)


if __name__ == "__main__":
    main()

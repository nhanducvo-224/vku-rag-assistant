"""Kiểm thử tự động Smart Auto-Titling & Decoupled Background Generation.

Chạy:
    .\\venv\\Scripts\\python.exe -m src.scripts.test_background_and_titling
"""

from __future__ import annotations

import json
import logging
import sys
import time
import uuid
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from src.api.main import app  # noqa: E402
from src.db.database import SessionLocal  # noqa: E402
from src.db.models import User  # noqa: E402
from src.rag.title_generator import DEFAULT_CONVERSATION_TITLE  # noqa: E402


def _parse_sse(raw_text: str) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    tokens: list[str] = []
    citations: list[dict[str, Any]] = []
    title_ev: dict[str, Any] = {}
    done: dict[str, Any] = {}
    for block in raw_text.split("\n\n"):
        if not block.strip():
            continue
        ev, data_lines = "", []
        for ln in block.splitlines():
            if ln.startswith("event:"):
                ev = ln[6:].strip()
            elif ln.startswith("data:"):
                data_lines.append(ln[5:].strip())
        if not data_lines:
            continue
        payload = json.loads("\n".join(data_lines))
        if ev == "meta":
            meta = payload
        elif ev == "token":
            tokens.append(payload.get("text", ""))
        elif ev == "citations":
            citations = payload if isinstance(payload, list) else []
        elif ev == "title":
            title_ev = payload
        elif ev == "done":
            done = payload
    return {
        "meta": meta,
        "answer": "".join(tokens),
        "citations": citations,
        "title_event": title_ev,
        "done": done,
    }


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(name)s | %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("chromadb").setLevel(logging.WARNING)

    email = f"test_bg_{uuid.uuid4().hex[:8]}@vku.udn.vn"
    password = "vku_password_123"

    with TestClient(app) as client:
        reg = client.post(
            "/api/auth/register",
            json={
                "email": email,
                "password": password,
                "full_name": "Tester BG",
                "default_audience": "sinh_vien",
            },
        )
        assert reg.status_code == 201, reg.text
        token = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # =====================================================================
        # TEST 1: Smart Auto-Titling ("chào bạn" -> tạm; câu sau -> tiêu đề ngắn)
        # =====================================================================
        r1 = client.post(
            "/api/chat/stream",
            headers=headers,
            json={"query": "chào bạn", "audience": "sinh_vien"},
        )
        assert r1.status_code == 200
        sse1 = _parse_sse(r1.text)
        conv_id = sse1["meta"]["conversation_id"]
        d1 = client.get(f"/api/conversations/{conv_id}", headers=headers).json()
        print(f"[TEST 1 - Turn 1] title={d1['title']!r} | updated_at={d1['updated_at']!r}")
        assert d1["title"] == DEFAULT_CONVERSATION_TITLE, f"Expected default title, got {d1['title']!r}"
        assert d1["updated_at"].endswith(("Z", "+00:00")), f"Timestamp missing UTC tz: {d1['updated_at']}"

        r2 = client.post(
            "/api/chat/stream",
            headers=headers,
            json={
                "query": "Sinh viên đi thi trễ 20 phút bị xử lý thế nào?",
                "audience": "sinh_vien",
                "conversation_id": conv_id,
            },
        )
        assert r2.status_code == 200
        sse2 = _parse_sse(r2.text)
        d2 = client.get(f"/api/conversations/{conv_id}", headers=headers).json()
        new_title = d2["title"]
        print(f"[TEST 1 - Turn 2] event:title={sse2['title_event']!r} | DB title={new_title!r}")
        assert sse2["title_event"].get("title") == new_title
        assert new_title != DEFAULT_CONVERSATION_TITLE and "chào" not in new_title.lower()
        assert len(new_title.split()) <= 12
        print("[PASS] TEST 1: Smart Auto-Titling hoạt động chính xác!")

        # =====================================================================
        # TEST 2: Client ngắt kết nối SSE giữa chừng -> tác vụ nền vẫn hoàn tất
        # =====================================================================
        conv2_id = None
        with client.stream(
            "POST",
            "/api/chat/stream",
            headers=headers,
            json={
                "query": "Sinh viên bị đình chỉ thi thì bị xử lý điểm thế nào?",
                "audience": "sinh_vien",
            },
        ) as stream_resp:
            assert stream_resp.status_code == 200
            # Chỉ đọc đúng event đầu tiên (meta) rồi đóng kết nối đột ngột (giả lập tắt tab)
            for raw_line in stream_resp.iter_lines():
                if raw_line.startswith("data:"):
                    payload = json.loads(raw_line[5:].strip())
                    if "conversation_id" in payload:
                        conv2_id = payload["conversation_id"]
                        print(
                            f"[TEST 2] Đã nhận meta (conv_id={conv2_id[:8]}..., job_id={payload.get('job_id','')[:8]}...) -> NGẮT KẾT NỐI SSE NGAY!"
                        )
                        break

        assert conv2_id is not None

        # Chờ tác vụ nền chạy xong hoàn toàn (tối đa 30s)
        final_detail = None
        for _ in range(60):
            det = client.get(f"/api/conversations/{conv2_id}", headers=headers).json()
            if not det["is_generating"] and len(det["messages"]) >= 2:
                final_detail = det
                break
            time.sleep(0.5)

        assert final_detail is not None, "Tác vụ nền không hoàn tất sau khi client ngắt kết nối!"
        assistant_msgs = [m for m in final_detail["messages"] if m["role"] == "assistant"]
        assert len(assistant_msgs) == 1 and len(assistant_msgs[0]["content"]) > 30
        assert len(assistant_msgs[0]["citations"]) > 0
        print(
            f"[TEST 2] Sau khi ngắt kết nối: DB đã lưu đủ {len(final_detail['messages'])} tin nhắn | "
            f"title={final_detail['title']!r} | assistant_len={len(assistant_msgs[0]['content'])} | "
            f"citations={len(assistant_msgs[0]['citations'])}"
        )
        print("[PASS] TEST 2: Decoupled Background Generation chạy xong & lưu đủ vào data/app.db!")

    # Dọn user test tạm khỏi data/app.db (giữ nguyên toàn bộ dữ liệu thật của user)
    with SessionLocal() as db:
        u = db.query(User).filter(User.email == email).first()
        if u is not None:
            db.delete(u)
            db.commit()

    print("\n=== TỔNG KẾT: 2/2 PASS ===")


if __name__ == "__main__":
    main()

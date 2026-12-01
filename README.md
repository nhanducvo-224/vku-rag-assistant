# 🎓 VKU RAG Assistant — Trợ lý ảo Tư vấn Học vụ & Tuyển sinh VKU

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TailwindCSS](https://img.shields.io/badge/Tailwind_CSS-v4-06B6D4?logo=tailwindcss&logoColor=white)
![ChromaDB](https://img.shields.io/badge/Vector_DB-ChromaDB-FF6F00)
![Gemini](https://img.shields.io/badge/LLM_%26_Embedding-Google_Gemini-4285F4?logo=google&logoColor=white)

**VKU RAG Assistant** là hệ thống trợ lý ảo hỏi đáp và tóm tắt tài liệu học vụ thông minh dành cho **Sinh viên** và **Học sinh lớp 12** tìm hiểu về **Trường Đại học Công nghệ Thông tin và Truyền thông Việt – Hàn (VKU)**.

Hệ thống giải quyết bài toán tra cứu trên kho văn bản thực tế đa định dạng của nhà trường (tệp Word bảng học phần 13 cột gộp ô và tệp PDF ảnh quét quy chế) bằng kiến trúc lai **Hybrid RAG (Dense Vector + BM25 + RRF)** kết hợp **Truy vấn dữ liệu có cấu trúc (Text-to-Filter SQL)**[cite: 18].

---

## ✨ Tính năng nổi bật

### 1. Lõi suy luận AI & Truy xuất đa nhánh
* **Hybrid Search (ChromaDB + BM25 + RRF):** Kết hợp tìm kiếm ngữ nghĩa (`gemini-embedding-001`, Cosine + HNSW) với tìm kiếm từ khóa chính xác (`BM25Okapi`) bằng thuật toán hợp nhất xếp hạng nghịch đảo `RRF (k=60)`, có đa dạng hóa nguồn theo năm ban hành và tự động ghép các điều khoản dài liền kề[cite: 18].
* **Structured Course Query (`courses.db`):** Dịch câu hỏi ngôn ngữ tự nhiên (kể cả lỗi gõ chính tả như *"mô học"*, *"kì 2 năm 3"*) sang bộ lọc JSON có cấu trúc và truy vấn SQL tham số hóa trên hơn **2.157 bản ghi học phần** thuộc **13+ ngành/chuyên ngành**, khắc phục triệt để giới hạn của RAG truyền thống trên dữ liệu bảng[cite: 18].
* **Chống ảo giác & Trích dẫn nguồn gốc:** Mọi câu trả lời đều đính kèm trích dẫn tới cấp Chương/Điều/Trang, cho phép mở cửa sổ đối chiếu nguyên văn đoạn trích (`snippet`) và truy cập trực tiếp liên kết tài liệu gốc (`source_url`)[cite: 18].
* **Đối chiếu xung đột phiên bản & Thích ứng đối tượng:** Tự động đối chiếu quy định cũ (2018) với chương trình đào tạo mới (2024–2026); tự điều chỉnh văn phong và bổ sung giải thích thuật ngữ đại học (tín chỉ, học phần, PLO) khi ở chế độ **Học sinh lớp 12**[cite: 18].
* **Tối ưu độ trễ & Độ tin cậy:** Tích hợp **Chitchat Fast-path** (`< 1ms`), phân tầng model tốc độ cao (`FAST_LLM_MODELS`) và **Circuit Breaker Cooldown 180s** tự động xoay vòng khi API quá tải[cite: 18].

### 2. Đường ống thu thập & Nạp dữ liệu tự động
* **VKUCrawler & Smart Parsers:** Khảo sát tự động **82 tài liệu** từ cổng đào tạo `daotao.vku.udn.vn`, chuyển đổi chuẩn xác bảng Word gộp ô và thực hiện Batch Vision OCR (4 trang/request kèm checkpoint `.cache`) cho tệp PDF ảnh quét[cite: 18].
* **Nạp tăng tiến (Incremental Ingestion):** Kiểm tra mã băm `SHA-256` và dấu vân tay metadata để chỉ xử lý tệp mới hoặc có thay đổi, đồng bộ đồng thời `ChromaDB` và `courses.db` mà không ảnh hưởng đến dữ liệu người dùng[cite: 18].

### 3. Ứng dụng Web Full-stack thời gian thực
* **Streaming SSE & Chạy nền độc lập:** Truyền phát câu trả lời từng token qua Server-Sent Events (`SSE`); tách biệt tác vụ sinh nội dung vào `asyncio.Task` chạy nền giúp hoàn tất và lưu câu trả lời đầy đủ ngay cả khi người dùng đóng tab giữa chừng[cite: 18].
* **Xác thực JWT & Quản lý hội thoại:** Hỗ trợ cả **Khách vãng lai (Guest)** lẫn **Người dùng đăng nhập** (`bcrypt` + `JWT`), tự động đặt tiêu đề hội thoại thông minh (`Smart Auto-Titling`) và hỏi nối tiếp nhiều lượt (`Multi-turn Query Rewriting`)[cite: 18].

---

## 🏗️ Kiến trúc hệ thống

```mermaid
flowchart TD
    User([Người dùng: Sinh viên VKU / Học sinh lớp 12]) <--> FE[Frontend: ReactJS 19 + Vite + Tailwind CSS v4]
    FE <-->|REST API / JWT / SSE Stream| BE[Backend: FastAPI + GenerationManager]

    BE <--> AppDB[(data/app.db\nSQLite: users, conversations, messages)]
    BE <--> Engine[VKURAGEngine]

    subgraph CoreAI [Tầng Lõi Suy Luận AI]
        Engine --> FastPath[Chitchat Fast-path < 1ms]
        Engine --> Rewriter[QueryRewriter\nMulti-turn 6 tin gần nhất]
        Rewriter --> Router[QueryRouter]
        Router -->|Summary| Summarizer[DocumentSummarizer\nDirect / Map-Reduce]
        Router -->|Q&A + Keyword Gate| CourseSQL[CourseQueryService\nText-to-Filter JSON]
        Router -->|Q&A Unstructured| Hybrid[HybridRetriever\nVector + BM25 + RRF]
        Summarizer & CourseSQL & Hybrid --> LLM[GeminiLLMClient\nFallback + Cooldown 180s]
    end

    CourseSQL <--> CoursesDB[(data/courses.db\n2.157+ học phần / 13+ ngành)]
    Hybrid <--> ChromaDB[(data/chroma_db\n1.297 chunks + HNSW)]
    Summarizer <--> Processed[(data/processed/*.md)]

    VKU[(daotao.vku.udn.vn)] --> Crawler[VKUCrawler + DOCX/Batch OCR] --> Processed
```

---

## 📂 Cấu trúc thư mục dự án

```text
vku-rag-assistant/
├── .env.example                      # Mẫu cấu hình biến môi trường
├── requirements.txt                  # Danh sách thư viện Python Backend
├── data/
│   ├── crawl_manifest.json           # Danh mục 82 tài liệu thu thập kèm source_url
│   ├── metadata_catalog.json         # Siêu dữ liệu động từng tài liệu (SHA-256, locked)
│   ├── chroma_db/                    # Kho Vector ChromaDB cục bộ (tự sinh khi ingest)
│   ├── courses.db                    # Kho dữ liệu học phần có cấu trúc (tự sinh khi ingest)
│   └── app.db                        # CSDL ứng dụng Auth & Lịch sử chat (tự sinh khi chạy API)
├── src/
│   ├── config.py                     # Cấu hình tập trung (models, batch, timeout, paths)
│   ├── parse_docx.py                 # Chuyển đổi Word CTĐT bảng gộp ô sang Markdown
│   ├── parse_pdf_ocr.py              # Batch OCR PDF ảnh scan (4 trang/req + cache)
│   ├── crawler/                      # VKUCrawler quét /ctdt & /quyche-quydinh
│   ├── ingestion/                    # Loader SHA-256, Chunkers, CourseParser, Embedder, Pipeline
│   ├── rag/                          # HybridRetriever, CourseQueryService, QueryRewriter, Summarizer, Engine
│   ├── db/                           # SQLAlchemy ORM models & repository cho app.db
│   ├── api/                          # FastAPI routes, JWT auth, SSE streaming, GenerationManager
│   └── scripts/                      # CLI đồng bộ dữ liệu, chat CLI và các bộ kiểm thử tự động
└── frontend/src/                     # Ứng dụng ReactJS (Vite + Tailwind CSS v4)
    ├── context/AuthContext.jsx       # Quản lý phiên đăng nhập JWT
    ├── services/api.js               # Giao tiếp REST API & SSE ReadableStream
    └── components/                   # Sidebar, ChatWindow, MessageBubble, CitationPanel, AuthModal
```

---

## 🚀 Hướng dẫn cài đặt và khởi chạy

### 1. Yêu cầu môi trường
* **Python:** `3.11+`
* **Node.js:** `18+` (kèm `npm`)
* **Google Gemini API Key:** Lấy miễn phí tại [Google AI Studio](https://aistudio.google.com/)

### 2. Cài đặt Backend & Biến môi trường
```bash
# Clone repository
git clone [https://github.com/nhanducvo-224/vku-rag-assistant.git](https://github.com/nhanducvo-224/vku-rag-assistant.git)
cd vku-rag-assistant

# Tạo và kích hoạt môi trường ảo (Windows PowerShell)
python -m venv venv
.\venv\Scripts\Activate.ps1

# Cài đặt thư viện Python
pip install -r requirements.txt

# Tạo file cấu hình .env từ mẫu và điền GEMINI_API_KEY
copy .env.example .env
```

### 3. Thu thập & Nạp dữ liệu vào kho tri thức
```bash
# Khảo sát danh mục tài liệu trên cổng đào tạo VKU
python -m src.scripts.sync_vku_data --dry-run

# Tải tài liệu, chuyển đổi sang Markdown và nạp tăng tiến vào ChromaDB + courses.db
python -m src.scripts.sync_vku_data --crawl --parse --ingest
```

### 4. Khởi chạy hệ thống Web App
Mở **2 cửa sổ terminal** tại thư mục gốc dự án:

* **Terminal 1 — Khởi chạy Backend FastAPI (cổng `8000`):**
  ```bash
  .\venv\Scripts\python.exe -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000 --reload
  ```
* **Terminal 2 — Khởi chạy Frontend ReactJS (cổng `5173`):**
  ```bash
  cd frontend
  npm install
  npm run dev
  ```
Truy cập ứng dụng tại: **`http://127.0.0.1:5173`**[cite: 18]

---

## 📊 Kết quả kiểm thử & Hiệu năng thực nghiệm

Hệ thống đã được kiểm chứng qua 4 bộ kiểm thử tự động và đo đạc độ trễ thực tế trên kho dữ liệu **57 tài liệu (1.297 chunks & 2.157+ học phần)**[cite: 18]:

| Bộ kiểm thử / Kịch bản | Kết quả | Ghi chú kỹ thuật |
| :--- | :---: | :--- |
| `test_retrieval.py` (Top-K Semantic Search) | **5/5 PASS** | Độ tương đồng Cosine đạt `0.7290 – 0.7999` trên các câu hỏi quy chế & CTĐT[cite: 18]. |
| `eval_rag.py` (Q&A, Summary, Chống bịa đặt) | **6/6 PASS** | Đối chiếu chuẩn CĐR ngoại ngữ 2018 vs 2024; từ chối chính xác khi hỏi dữ liệu chưa có (học phí)[cite: 18]. |
| `eval_courses_and_fixes.py` (SQL & Mở rộng ngành) | **8/8 PASS** | Lọc tổ hợp học kỳ/năm học/tín chỉ/tiên quyết chính xác 100%; tự động hoạt động trên ngành mới cào[cite: 18]. |
| `test_app_5b.py` (Auth JWT, Guest, Multi-turn) | **6/6 PASS** | Xác thực JWT, tách biệt `app.db` với `courses.db`, viết lại câu hỏi nối tiếp chính xác[cite: 18]. |
| **Latency: Câu chào hỏi (`Chitchat Fast-path`)** | **0.000s** | Bỏ qua RAG & Embedding, 0 nguồn nhiễu[cite: 18]. |
| **Latency: Truy vấn quy chế (`Hybrid RAG`)** | **2.394s** | Thời gian xuất hiện token đầu tiên (TTFT): `0.960s` trên 1.297 chunks[cite: 18]. |

---

## 👨‍💻 Tác giả & Thông tin học phần

* **Sinh viên thực hiện:** Võ Đức Nhân — Mã sinh viên: `24IT188`[cite: 18]
* **Lớp / Chuyên ngành:** `24SE1` — Trí tuệ nhân tạo[cite: 18]
* **Học phần:** Đồ án Cơ sở 4 — Khoa Khoa học Máy tính, Trường Đại học CNTT&TT Việt – Hàn (VKU)[cite: 18]
* **Giảng viên hướng dẫn:** Th.S Trịnh Thị Ngọc Linh[cite: 18]
"""Tầng nạp dữ liệu (Data Ingestion) của VKU RAG Assistant.

Luồng xử lý::

    loader (quét file .md)  ->  metadata (suy luận + catalog JSON)
        ->  chunkers (cắt theo loại tài liệu)  ->  embedder (Gemini)
        ->  vector_store (ChromaDB)

``pipeline.IngestionPipeline`` điều phối toàn bộ các bước trên và hỗ trợ
nạp tăng tiến (chỉ embed file mới/thay đổi).
"""

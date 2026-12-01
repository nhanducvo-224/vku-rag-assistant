"""VKURAGEngine (Facade) & QueryRouter điều phối luồng Hỏi đáp (Q&A) và Tóm tắt (Summary)."""

from __future__ import annotations

import logging
import re
import time
import unicodedata
from collections.abc import Iterator
from typing import Any, Literal

from src import config
from src.ingestion.embedder import GeminiEmbedder
from src.ingestion.vector_store import ChromaVectorStore
from src.rag.course_query import CourseQueryService, normalize_user_query
from src.rag.llm_client import GeminiLLMClient
from src.rag.models import Citation, RAGMode, RAGResponse, RetrievedChunk
from src.rag.prompts import (
    build_citation_from_metadata,
    build_qa_system_prompt,
    build_qa_user_prompt,
)
from src.rag.query_rewriter import QueryRewriter
from src.rag.retriever import HybridRetriever
from src.rag.summarizer import DocumentSummarizer

logger = logging.getLogger(__name__)


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text.lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", s.replace("đ", "d")).strip()


_CHITCHAT_GREETING_RE = re.compile(
    r"^(?:xin\s+chao|chao|hi+|hello+|helo+|hey+|alo+|good\s+(?:morning|afternoon|evening))"
    r"(?:\s+(?:ban|ad|admin|bot|tro\s+ly|thay|co|vku|nha|nhe|a|oi|buoi\s+(?:sang|chieu|toi)))*[\s!?,.:~]*$"
)
_CHITCHAT_THANKS_RE = re.compile(
    r"^(?:(?:ok(?:e|ay)?\s+)?(?:cam\s+on(?:\s+(?:ban|ad|bot|nhieu|nha|nhe|a))?|"
    r"thanks?(?:\s+you)?|tks|ty)|ok(?:e|ay)?(?:\s+(?:ban|nha|nhe))?)[\s!?,.:~]*$"
)
_CHITCHAT_ROLE_RE = re.compile(
    r"^(?:ban\s+la\s+ai|ban\s+lam\s+duoc\s+gi|ban\s+co\s+the\s+giup\s+gi|"
    r"gioi\s+thieu\s+ve\s+ban|huong\s+dan\s+su\s+dung)[\s!?,.:~]*$"
)


def is_chitchat_query(query: str) -> bool:
    """Kiểm tra nhanh câu hỏi có thuộc nhóm chào hỏi/xã giao không."""
    return _match_chitchat_response(query) is not None


def _match_chitchat_response(query: str, audience: str = "sinh_vien") -> str | None:
    """Fast-path cho câu chào hỏi/cảm ơn/hỏi vai trò bot (0ms, 0 gọi RAG/LLM, 0 citations)."""
    cleaned = query.strip()
    if not cleaned or len(cleaned) > 64:
        return None
    folded = _fold(cleaned)

    if _CHITCHAT_THANKS_RE.match(folded):
        return (
            "Không có gì ạ! Nếu bạn cần tra cứu thêm về **chương trình đào tạo, mã học phần, "
            "quy chế thi hay chuẩn đầu ra của VKU**, cứ nhắn cho mình bất cứ lúc nào nhé."
        )

    if _CHITCHAT_GREETING_RE.match(folded) or _CHITCHAT_ROLE_RE.match(folded):
        if audience == "hoc_sinh_12":
            return (
                "Xin chào bạn! Mình là **Trợ lý Tư vấn Học vụ & Tuyển sinh VKU**.\n\n"
                "Mình có thể hỗ trợ bạn tìm hiểu nhanh về:\n"
                "- **Các ngành & chương trình đào tạo** tại VKU (CNTT, Trí tuệ nhân tạo, An toàn thông tin, Công nghệ tài chính, Marketing, Vi mạch bán dẫn...)\n"
                "- **Khung môn học, số tín chỉ & cơ hội việc làm** sau khi tốt nghiệp\n"
                "- **Điều kiện tốt nghiệp & chuẩn đầu ra Ngoại ngữ**\n\n"
                "Bạn đang quan tâm đến ngành học nào tại VKU?"
            )
        return (
            "Chào bạn! Mình là **Trợ lý Học vụ VKU**.\n\n"
            "Mình có thể hỗ trợ bạn tra cứu nhanh (kèm trích dẫn tài liệu gốc):\n"
            "- **Khung CTĐT & bảng học phần** (lọc theo ngành, học kỳ, năm học, số tín chỉ, môn học trước/tiên quyết)\n"
            "- **Quy chế thi kết thúc học phần & xử lý vi phạm**\n"
            "- **Chuẩn đầu ra Ngoại ngữ / Tin học** và **tóm tắt nhanh** từng văn bản\n\n"
            "Bạn cần tra cứu thông tin gì hôm nay?"
        )

    return None


class QueryRouter:
    """Bộ định tuyến nhẹ nhận diện ý định tóm tắt toàn văn bản vs hỏi đáp chi tiết."""

    _SUMMARY_PATTERNS: tuple[str, ...] = (
        r"\btom tat\b",
        r"\btong quan\b",
        r"\bkhai quat\b",
        r"\bgioi thieu chung\b",
        r"\bgioi thieu ve nganh\b",
        r"\bgioi thieu nganh\b",
        r"\bnhung quy dinh quan trong\b",
        r"\bquy dinh quan trong nhat\b",
        r"\bdiem chinh\b",
        r"\bnoi dung chinh\b",
        r"\bcan nho trong quy\b",
    )
    _HS12_PATTERNS: tuple[str, ...] = (
        r"\bhoc sinh lop 12\b",
        r"\blop 12\b",
        r"\bxet tuyen\b",
        r"\bnguyen vong\b",
        r"\bthi sinh\b",
    )

    def __init__(self, summarizer: DocumentSummarizer) -> None:
        self.summarizer = summarizer

    def route(
        self,
        query: str,
        explicit_mode: Literal["auto", "qa", "summary"] = "auto",
        target_doc: str | None = None,
    ) -> tuple[RAGMode, dict[str, Any] | None]:
        """Xác định ``(mode, matched_doc)`` cho câu hỏi."""
        if explicit_mode == "qa":
            return "qa", None

        if explicit_mode == "summary":
            doc = self.summarizer.find_document(target_doc or query)
            return "summary", doc

        # Chế độ "auto": kiểm tra tín hiệu tóm tắt + có tài liệu khớp trong catalog
        folded = _fold(query)
        has_summary_intent = any(re.search(pat, folded) for pat in self._SUMMARY_PATTERNS)
        if has_summary_intent:
            matched = self.summarizer.find_document(target_doc or query)
            if matched is not None:
                return "summary", matched

        return "qa", None

    def infer_audience(self, query: str, default_audience: str = "sinh_vien") -> str:
        """Tự động nhận diện đối tượng học sinh lớp 12 nếu câu hỏi nhắc rõ."""
        if default_audience == "hoc_sinh_12":
            return "hoc_sinh_12"
        folded = _fold(query)
        if any(re.search(pat, folded) for pat in self._HS12_PATTERNS):
            return "hoc_sinh_12"
        return default_audience


class VKURAGEngine:
    """Facade trung tâm kết nối ``HybridRetriever``, ``DocumentSummarizer`` và ``GeminiLLMClient``."""

    def __init__(
        self,
        vector_store: ChromaVectorStore | None = None,
        embedder: GeminiEmbedder | None = None,
        llm_client: GeminiLLMClient | None = None,
        retriever: HybridRetriever | None = None,
        summarizer: DocumentSummarizer | None = None,
        course_query_service: CourseQueryService | None = None,
        query_rewriter: QueryRewriter | None = None,
    ) -> None:
        self.vector_store = vector_store or ChromaVectorStore()
        self.embedder = embedder or GeminiEmbedder()
        self.llm = llm_client or GeminiLLMClient()
        self.fast_llm = GeminiLLMClient(models=config.FAST_LLM_MODELS)
        self.retriever = retriever or HybridRetriever(
            vector_store=self.vector_store,
            embedder=self.embedder,
        )
        self.summarizer = summarizer or DocumentSummarizer(llm_client=self.llm)
        self.course_query = course_query_service or CourseQueryService(llm_client=self.fast_llm)
        self.query_rewriter = query_rewriter or QueryRewriter(llm_client=self.fast_llm)
        self.router = QueryRouter(self.summarizer)

    # ------------------------------------------------------------------ public
    def list_documents(self) -> list[dict[str, Any]]:
        """Liệt kê động danh sách tài liệu hiện có trong catalog."""
        return self.summarizer.list_documents()

    def refresh(self) -> None:
        """Nạp lại catalog, chỉ mục BM25 và cache courses.db sau khi ingest tài liệu mới."""
        self.summarizer.refresh_catalog()
        self.retriever.refresh_index()
        self.course_query.refresh()

    def _retrieve_qa_context(
        self,
        query: str,
        top_k: int,
        filters: dict[str, Any] | None,
        timings: dict[str, float] | None = None,
    ) -> tuple[list[RetrievedChunk], list[Citation], dict[str, Any]]:
        """Hợp nhất luồng truy vấn bảng học phần (SQLite) và HybridRetriever (Chroma + BM25)."""
        normalized_q = normalize_user_query(query)

        t0 = time.perf_counter()
        course_res = self.course_query.resolve(normalized_q, sidebar_filters=filters)
        if timings is not None:
            timings["course_query"] = round(time.perf_counter() - t0, 4)

        if course_res.is_course_query:
            chunks = list(course_res.chunks)
            citations = list(course_res.citations)
            extra_meta: dict[str, Any] = {
                "course_query": True,
                "course_rows": course_res.total_rows,
                "course_filters": course_res.filters_used,
            }
            if course_res.need_unstructured_rag:
                t_rag = time.perf_counter()
                rag_chunks = self.retriever.retrieve(query=normalized_q, top_k=top_k, filters=filters)
                if timings is not None:
                    timings["hybrid_retrieve"] = round(time.perf_counter() - t_rag, 4)
                chunks.extend(rag_chunks)
                seen_labels = {c.label for c in citations}
                for cit in self._dedupe_citations(rag_chunks):
                    if cit.label not in seen_labels:
                        seen_labels.add(cit.label)
                        citations.append(cit)
            elif timings is not None:
                timings["hybrid_retrieve"] = 0.0
            return chunks, citations, extra_meta

        t_rag = time.perf_counter()
        chunks = self.retriever.retrieve(query=normalized_q, top_k=top_k, filters=filters)
        if timings is not None:
            timings["hybrid_retrieve"] = round(time.perf_counter() - t_rag, 4)
        citations = self._dedupe_citations(chunks)
        return chunks, citations, {"course_query": False}

    @staticmethod
    def _log_timings(label: str, query: str, timings: dict[str, float]) -> None:
        parts = " | ".join(f"{k}={v:.3f}s" for k, v in timings.items())
        logger.info("[TIMING:%s] %s | q=%r", label, parts, query[:80])

    def ask(
        self,
        query: str,
        mode: Literal["auto", "qa", "summary"] = "auto",
        audience: str = "sinh_vien",
        filters: dict[str, Any] | None = None,
        top_k: int = config.DEFAULT_TOP_K,
        target_doc: str | None = None,
        temperature: float | None = None,
        history: list[dict[str, Any]] | None = None,
    ) -> RAGResponse:
        """Xử lý trọn gói một truy vấn (Hỏi đáp hoặc Tóm tắt) và trả về ``RAGResponse``."""
        t_start = time.perf_counter()
        timings: dict[str, float] = {
            "chitchat_check": 0.0,
            "query_rewrite": 0.0,
            "course_query": 0.0,
            "hybrid_retrieve": 0.0,
            "llm_first_token": 0.0,
            "total": 0.0,
        }

        # 0. Chitchat fast-path (0 RAG, 0 citations, < 1ms)
        t_cc = time.perf_counter()
        chitchat_ans = _match_chitchat_response(query, audience=audience) if mode != "summary" else None
        timings["chitchat_check"] = round(time.perf_counter() - t_cc, 4)
        if chitchat_ans is not None:
            timings["total"] = round(time.perf_counter() - t_start, 4)
            self._log_timings("ask-fastpath", query, timings)
            return RAGResponse(
                answer=chitchat_ans,
                mode="qa",
                citations=[],
                retrieved_chunks=[],
                model_used="fast-path",
                audience=audience,
                query=query,
                metadata={"fast_path": True, "timings": timings},
            )

        t_rw = time.perf_counter()
        standalone_query = (
            self.query_rewriter.rewrite(query, history=history)
            if history and mode != "summary"
            else query
        )
        timings["query_rewrite"] = round(time.perf_counter() - t_rw, 4)

        resolved_audience = self.router.infer_audience(standalone_query, default_audience=audience)
        resolved_mode, matched_doc = self.router.route(
            standalone_query,
            explicit_mode=mode,
            target_doc=target_doc,
        )

        if resolved_mode == "summary":
            target = matched_doc["source_file"] if matched_doc else (target_doc or standalone_query)
            try:
                t_llm = time.perf_counter()
                resp = self.summarizer.summarize(
                    target=target,
                    audience=resolved_audience,
                    user_request=standalone_query,
                    temperature=temperature if temperature is not None else config.SUMMARY_TEMPERATURE,
                )
                timings["llm_first_token"] = round(time.perf_counter() - t_llm, 4)
                timings["total"] = round(time.perf_counter() - t_start, 4)
                resp.metadata["timings"] = timings
                self._log_timings("ask-summary", query, timings)
                return resp
            except FileNotFoundError as exc:
                if mode == "summary":
                    return RAGResponse(
                        answer=str(exc),
                        mode="summary",
                        citations=[],
                        retrieved_chunks=[],
                        model_used="",
                        audience=resolved_audience,
                        query=query,
                        metadata={"error": "document_not_found", "timings": timings},
                    )
                logger.info("Không tìm thấy tài liệu để tóm tắt (%s) -> chuyển sang Q&A.", exc)

        # Luồng Q&A (tự động kết hợp CourseQueryService SQLite + HybridRetriever)
        chunks, citations, qa_meta = self._retrieve_qa_context(
            query=standalone_query,
            top_k=top_k,
            filters=filters,
            timings=timings,
        )
        sys_prompt = build_qa_system_prompt(audience=resolved_audience)
        user_prompt = build_qa_user_prompt(query=standalone_query, chunks=chunks)

        t_llm = time.perf_counter()
        answer, model_used = self.llm.generate(
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            temperature=temperature if temperature is not None else config.TEMPERATURE,
        )
        timings["llm_first_token"] = round(time.perf_counter() - t_llm, 4)
        timings["total"] = round(time.perf_counter() - t_start, 4)
        self._log_timings("ask", query, timings)

        return RAGResponse(
            answer=answer,
            mode="qa",
            citations=citations,
            retrieved_chunks=chunks,
            model_used=model_used,
            audience=resolved_audience,
            query=query,
            metadata={
                "filters": filters or {},
                "top_k": top_k,
                "standalone_query": standalone_query,
                "timings": timings,
                **qa_meta,
            },
        )

    def ask_stream(
        self,
        query: str,
        mode: Literal["auto", "qa", "summary"] = "auto",
        audience: str = "sinh_vien",
        filters: dict[str, Any] | None = None,
        top_k: int = config.DEFAULT_TOP_K,
        target_doc: str | None = None,
        temperature: float | None = None,
        history: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], Iterator[str]]:
        """Phiên bản streaming sẵn sàng cho SSE FastAPI kèm Timing Profiler & Chitchat Fast-Path."""
        t_start = time.perf_counter()
        timings: dict[str, float] = {
            "chitchat_check": 0.0,
            "query_rewrite": 0.0,
            "course_query": 0.0,
            "hybrid_retrieve": 0.0,
            "llm_first_token": 0.0,
            "total": 0.0,
        }

        # 0. Chitchat fast-path
        t_cc = time.perf_counter()
        chitchat_ans = _match_chitchat_response(query, audience=audience) if mode != "summary" else None
        timings["chitchat_check"] = round(time.perf_counter() - t_cc, 4)
        if chitchat_ans is not None:
            self.llm.last_model_used = "fast-path"

            def _fast_iter() -> Iterator[str]:
                yield chitchat_ans
                timings["total"] = round(time.perf_counter() - t_start, 4)
                self._log_timings("stream-fastpath", query, timings)

            return {
                "mode": "qa",
                "audience": audience,
                "citations": [],
                "retrieved_chunks": [],
                "fast_path": True,
                "timings": timings,
            }, _fast_iter()

        t_rw = time.perf_counter()
        standalone_query = (
            self.query_rewriter.rewrite(query, history=history)
            if history and mode != "summary"
            else query
        )
        timings["query_rewrite"] = round(time.perf_counter() - t_rw, 4)

        resolved_audience = self.router.infer_audience(standalone_query, default_audience=audience)
        resolved_mode, matched_doc = self.router.route(
            standalone_query,
            explicit_mode=mode,
            target_doc=target_doc,
        )

        if resolved_mode == "summary":
            target = matched_doc["source_file"] if matched_doc else (target_doc or standalone_query)
            try:
                return self.summarizer.summarize_stream(
                    target=target,
                    audience=resolved_audience,
                    user_request=standalone_query,
                    temperature=temperature if temperature is not None else config.SUMMARY_TEMPERATURE,
                )
            except FileNotFoundError as exc:
                if mode == "summary":
                    def _err_iter(msg: str = str(exc)) -> Iterator[str]:
                        yield msg
                    return {
                        "mode": "summary",
                        "audience": resolved_audience,
                        "citations": [],
                        "retrieved_chunks": [],
                        "error": "document_not_found",
                    }, _err_iter()

        chunks, citations, qa_meta = self._retrieve_qa_context(
            query=standalone_query,
            top_k=top_k,
            filters=filters,
            timings=timings,
        )
        sys_prompt = build_qa_system_prompt(audience=resolved_audience)
        user_prompt = build_qa_user_prompt(query=standalone_query, chunks=chunks)

        t_llm_call = time.perf_counter()
        raw_stream = self.llm.generate_stream(
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            temperature=temperature if temperature is not None else config.TEMPERATURE,
        )

        def _timed_stream() -> Iterator[str]:
            first = True
            for piece in raw_stream:
                if first:
                    timings["llm_first_token"] = round(time.perf_counter() - t_llm_call, 4)
                    first = False
                yield piece
            timings["total"] = round(time.perf_counter() - t_start, 4)
            self._log_timings("stream", query, timings)

        meta_info: dict[str, Any] = {
            "mode": "qa",
            "audience": resolved_audience,
            "citations": citations,
            "retrieved_chunks": chunks,
            "filters": filters or {},
            "top_k": top_k,
            "standalone_query": standalone_query,
            "timings": timings,
            **qa_meta,
        }
        return meta_info, _timed_stream()

    # ---------------------------------------------------------------- internal
    @staticmethod
    def _dedupe_citations(chunks: list[RetrievedChunk]) -> list[Citation]:
        seen: set[str] = set()
        citations: list[Citation] = []
        for chunk in chunks:
            cit = build_citation_from_metadata(chunk.metadata)
            if cit.label not in seen:
                seen.add(cit.label)
                citations.append(cit)
        return citations

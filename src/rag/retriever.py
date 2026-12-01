"""HybridRetriever: Kết hợp Vector Search (ChromaDB) + BM25 Keyword Search qua RRF.

Thiết kế động:
    * Tự đọc toàn bộ chunk đang có trong ChromaDB để dựng chỉ mục BM25 trong bộ nhớ.
    * Cung cấp ``refresh_index()`` để nạp lại chỉ mục ngay khi kho dữ liệu có file mới.
    * Hỗ trợ lọc động theo metadata (``doc_type``, ``major``, ``year``, ``source_file``).
    * Hỗ trợ tăng trọng số mã học phần, giảm trùng lặp nhánh song ngữ, truy xuất so sánh
      đa ngành động theo catalog và mở rộng ngữ cảnh cho Điều quy chế bị tách nhiều chunk.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from typing import Any

from rank_bm25 import BM25Okapi

from src import config
from src.ingestion.embedder import GeminiEmbedder
from src.ingestion.vector_store import ChromaVectorStore
from src.rag.models import RetrievedChunk

logger = logging.getLogger(__name__)

# Giữ nguyên mã học phần có dấu gạch ngang (vd: ENG-ELE1), số hiệu văn bản và từ tiếng Việt có dấu
_TOKEN_RE = re.compile(r"[0-9a-zA-Zà-ỹÀ-ỸđĐ]+(?:[-/][0-9a-zA-Zà-ỹÀ-ỸđĐ]+)*")
# Mã định danh đặc thù (vd: CS2020, AI2013, AI2014, ENG-ELE1)
_CODE_TOKEN_RE = re.compile(r"\b(?:[A-Z]{2,5}[-]?\d{3,4}|[A-Z]{2,5}-[A-Z0-9]{2,6})\b")
# Nhận diện nhánh song ngữ trong tên khối kiến thức / chuyên ngành
_BILINGUAL_RE = re.compile(r"\(\s*song\s+ngữ[^)]*\)", re.IGNORECASE)
_BILINGUAL_QUERY_HINTS = ("song ngu", "tieng nhat", "tieng han", "tieng anh", "nhat - viet", "han - viet", "anh - viet")


def _strip_doc_title_prefix(text: str) -> str:
    """Giảm nhiễu BM25 do tiêu đề tài liệu lặp lại ở đầu mọi chunk của cùng 1 file.

    Vẫn giữ lại phần Mục/Chương/Điều/Chuyên ngành (sau dấu ``|`` đầu tiên) và toàn bộ nội dung.
    """
    if not text.startswith("["):
        return text
    nl_idx = text.find("\n")
    first_line = text[:nl_idx] if nl_idx != -1 else text
    rest = text[nl_idx + 1 :] if nl_idx != -1 else ""
    if first_line.endswith("]") and "|" in first_line:
        after_title = first_line.split("|", 1)[1].rstrip("]").strip()
        return f"{after_title}\n{rest}".strip()
    return text


def _tokenize(text: str) -> list[str]:
    """Tách token nhẹ cho tiếng Việt & mã học phần (không phụ thuộc thư viện nặng)."""
    normalized = unicodedata.normalize("NFC", text).lower()
    tokens: list[str] = []
    for raw_tok in _TOKEN_RE.findall(normalized):
        tokens.append(raw_tok)
        # Nếu token chứa dấu '/' hoặc '-' (vd: 1130/qđ-đhvh, eng-ele1), thêm các mảnh con để khớp linh hoạt
        if "/" in raw_tok or "-" in raw_tok:
            for part in re.split(r"[-/]", raw_tok):
                if part and part != raw_tok:
                    tokens.append(part)
    return tokens


def _normalize_text(value: str) -> str:
    return unicodedata.normalize("NFC", value).strip().lower()


def _fold_text(value: str) -> str:
    """Bỏ dấu tiếng Việt và chuẩn hóa khoảng trắng để so khớp tên ngành linh hoạt."""
    s = unicodedata.normalize("NFD", value.lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.replace("đ", "d")
    return re.sub(r"\s+", " ", s).strip()


def _extract_query_codes(query: str) -> set[str]:
    return {m.group(0).upper() for m in _CODE_TOKEN_RE.finditer(query)}


def _contains_code(text: str, code: str) -> bool:
    return bool(re.search(rf"(?<![A-Z0-9]){re.escape(code)}(?![A-Z0-9])", text.upper()))


def _build_chroma_where(filters: dict[str, Any] | None) -> dict[str, Any] | None:
    """Chuyển dict lọc đơn giản sang cú pháp ``where`` của ChromaDB."""
    if not filters:
        return None
    clean_items = [
        {k: v}
        for k, v in filters.items()
        if v is not None and str(v).strip() != ""
    ]
    if not clean_items:
        return None
    if len(clean_items) == 1:
        return clean_items[0]
    return {"$and": clean_items}


def _matches_filters(meta: dict[str, Any], filters: dict[str, Any] | None) -> bool:
    """Kiểm tra một chunk metadata có thỏa mãn ``filters`` không (dùng cho BM25)."""
    if not filters:
        return True
    for key, expected in filters.items():
        if expected is None or str(expected).strip() == "":
            continue
        actual = meta.get(key)
        if actual is None:
            return False
        if _normalize_text(str(actual)) != _normalize_text(str(expected)):
            return False
    return True


class HybridRetriever:
    """Bộ truy xuất lai: Vector Search (cosine) + BM25 + Reciprocal Rank Fusion (RRF)."""

    def __init__(
        self,
        vector_store: ChromaVectorStore | None = None,
        embedder: GeminiEmbedder | None = None,
        rrf_k: int = config.RRF_K,
    ) -> None:
        self.vector_store = vector_store or ChromaVectorStore()
        self.embedder = embedder or GeminiEmbedder()
        self.rrf_k = rrf_k

        self._corpus_ids: list[str] = []
        self._corpus_texts: list[str] = []
        self._corpus_metas: list[dict[str, Any]] = []
        self._bm25: BM25Okapi | None = None
        self._available_majors: list[str] = []
        # Map (source_file, article) -> list[(chunk_index, corpus_idx)] để ghép các Điều bị tách chunk
        self._article_groups: dict[tuple[str, str], list[tuple[int, int]]] = {}

        self.refresh_index()

    # ------------------------------------------------------------------ public
    def refresh_index(self) -> int:
        """Đọc lại toàn bộ chunk từ ChromaDB và dựng lại chỉ mục BM25 + metadata index."""
        raw = self.vector_store._collection.get(include=["documents", "metadatas"])
        ids = raw.get("ids") or []
        docs = raw.get("documents") or []
        metas = raw.get("metadatas") or []

        self._corpus_ids = [str(cid) for cid in ids]
        self._corpus_texts = [doc or "" for doc in docs]
        self._corpus_metas = [dict(m or {}) for m in metas]

        # Thu thập động danh sách ngành hiện có trong kho (không hardcode)
        majors_seen: dict[str, str] = {}
        article_groups: dict[tuple[str, str], list[tuple[int, int]]] = {}

        for idx, meta in enumerate(self._corpus_metas):
            major = str(meta.get("major") or "").strip()
            if major and _fold_text(major) != "chung":
                majors_seen.setdefault(_fold_text(major), major)

            src = str(meta.get("source_file") or "").strip()
            article = str(meta.get("article") or "").strip()
            if src and article:
                c_idx = int(meta.get("chunk_index") or 0)
                article_groups.setdefault((src, article), []).append((c_idx, idx))

        # Sắp xếp ngành theo độ dài giảm dần để ưu tiên khớp cụm tên dài trước
        self._available_majors = sorted(majors_seen.values(), key=len, reverse=True)
        for key in article_groups:
            article_groups[key].sort(key=lambda pair: pair[0])
        self._article_groups = article_groups

        if self._corpus_texts:
            tokenized_corpus = [_tokenize(_strip_doc_title_prefix(text)) for text in self._corpus_texts]
            self._bm25 = BM25Okapi(tokenized_corpus, b=0.4)
        else:
            self._bm25 = None

        logger.info(
            "HybridRetriever: đã nạp %d chunks vào chỉ mục BM25 (%d ngành).",
            len(self._corpus_ids),
            len(self._available_majors),
        )
        return len(self._corpus_ids)

    def retrieve(
        self,
        query: str,
        top_k: int = config.DEFAULT_TOP_K,
        filters: dict[str, Any] | None = None,
    ) -> list[RetrievedChunk]:
        """Truy xuất ``top_k`` chunk phù hợp nhất bằng Vector + BM25 + RRF."""
        cleaned = query.strip()
        if not cleaned:
            return []

        # 1. Phát hiện truy vấn so sánh đa ngành (nếu chưa khóa filter major/source_file)
        if not (filters and (filters.get("major") or filters.get("source_file"))):
            mentioned_majors = self._detect_mentioned_majors(cleaned)
            if len(mentioned_majors) >= 2:
                return self._retrieve_multi_major(
                    query=cleaned,
                    majors=mentioned_majors,
                    top_k=top_k,
                    base_filters=filters,
                )

        ranked = self._retrieve_single(query=cleaned, top_k=top_k, filters=filters)
        if not (filters and filters.get("source_file")):
            ranked = self._apply_source_diversity(cleaned, ranked, top_k)

        selected = ranked[:top_k]
        selected = self._expand_split_articles(selected, max_extra=2)
        return selected

    # -------------------------------------------------------- multi-major logic
    def _detect_mentioned_majors(self, query: str) -> list[str]:
        """Tìm tất cả tên ngành có trong kho dữ liệu được nhắc tới trong câu hỏi."""
        folded_q = _fold_text(query)
        matched: list[str] = []
        for major in self._available_majors:
            folded_m = _fold_text(major)
            if folded_m and folded_m in folded_q:
                matched.append(major)
        return matched

    def _retrieve_multi_major(
        self,
        query: str,
        majors: list[str],
        top_k: int,
        base_filters: dict[str, Any] | None = None,
    ) -> list[RetrievedChunk]:
        """Truy xuất riêng cho từng ngành được nhắc đến rồi hợp nhất công bằng."""
        per_major_k = max(2, math.ceil(top_k / len(majors)))
        per_major_lists: list[list[RetrievedChunk]] = []

        for major in majors:
            sub_filters = dict(base_filters or {})
            sub_filters["major"] = major
            sub_ranked = self._retrieve_single(query=query, top_k=per_major_k, filters=sub_filters)
            per_major_lists.append(sub_ranked[:per_major_k])

        # Hợp nhất xen kẽ (round-robin) để mỗi ngành đều có đại diện ở nhóm đầu
        merged: list[RetrievedChunk] = []
        seen_ids: set[str] = set()
        max_len = max((len(lst) for lst in per_major_lists), default=0)

        for slot_idx in range(max_len):
            for lst in per_major_lists:
                if slot_idx < len(lst):
                    chunk = lst[slot_idx]
                    if chunk.chunk_id not in seen_ids:
                        seen_ids.add(chunk.chunk_id)
                        merged.append(chunk)
                        if len(merged) >= top_k:
                            return merged

        return merged[:top_k]

    # ------------------------------------------------------------ core single
    def _retrieve_single(
        self,
        query: str,
        top_k: int,
        filters: dict[str, Any] | None = None,
    ) -> list[RetrievedChunk]:
        candidate_k = max(top_k * 10, 60)

        # 1. Vector Search (ChromaDB)
        query_vec = self.embedder.embed_query(query)
        chroma_where = _build_chroma_where(filters)
        vec_results = self.vector_store.search(
            query_embedding=query_vec,
            top_k=candidate_k,
            filters=chroma_where,
        )

        # 2. BM25 Keyword Search
        bm25_results = self._search_bm25(query, top_k=candidate_k, filters=filters)

        # 3. Hợp nhất bằng Reciprocal Rank Fusion (RRF)
        fused: dict[str, RetrievedChunk] = {}

        for rank, item in enumerate(vec_results, start=1):
            rrf_gain = 1.0 / (self.rrf_k + rank)
            fused[item.chunk_id] = RetrievedChunk(
                chunk_id=item.chunk_id,
                text=item.text,
                score=rrf_gain,
                metadata=item.metadata,
                vector_score=item.score,
                vector_rank=rank,
            )

        for rank, (cid, text, meta, bm25_score) in enumerate(bm25_results, start=1):
            rrf_gain = 1.0 / (self.rrf_k + rank)
            if cid in fused:
                fused[cid].score += rrf_gain
                fused[cid].bm25_score = round(bm25_score, 4)
                fused[cid].bm25_rank = rank
            else:
                fused[cid] = RetrievedChunk(
                    chunk_id=cid,
                    text=text,
                    score=rrf_gain,
                    metadata=meta,
                    bm25_score=round(bm25_score, 4),
                    bm25_rank=rank,
                )

        # 4. Tăng trọng số khi khớp chính xác mã học phần trong bảng học phần
        query_codes = _extract_query_codes(query)
        if query_codes:
            # Bổ sung trực tiếp các chunk chứa đúng mã học phần từ corpus (tránh sót do top candidate)
            for idx, text in enumerate(self._corpus_texts):
                meta = self._corpus_metas[idx]
                if not _matches_filters(meta, filters):
                    continue
                if any(_contains_code(text, code) for code in query_codes):
                    cid = self._corpus_ids[idx]
                    if cid not in fused:
                        fused[cid] = RetrievedChunk(
                            chunk_id=cid,
                            text=text,
                            score=0.0,
                            metadata=meta,
                        )
            for chunk in fused.values():
                matched_codes = [c for c in query_codes if _contains_code(chunk.text, c)]
                if matched_codes:
                    # Cộng điểm ưu tiên rõ rệt cho khớp chính xác mã học phần
                    chunk.score += 0.025 * len(matched_codes)

        ranked = sorted(
            fused.values(),
            key=lambda c: (c.score, c.vector_score or 0.0, c.bm25_score or 0.0),
            reverse=True,
        )
        for chunk in ranked:
            chunk.score = round(chunk.score, 6)

        # 5. Giảm trùng lặp nhánh song ngữ khi tra cứu mã học phần
        if query_codes:
            ranked = self._dedupe_bilingual_course_chunks(query, ranked, query_codes)

        return ranked

    @staticmethod
    def _dedupe_bilingual_course_chunks(
        query: str,
        ranked: list[RetrievedChunk],
        query_codes: set[str],
    ) -> list[RetrievedChunk]:
        """Gộp/đẩy xuống cuối các chunk lặp lại cùng mã học phần ở nhánh song ngữ cùng 1 ngành.

        Tránh việc 1 ngành có 3-4 nhánh song ngữ chiếm sạch toàn bộ slot của ngành khác.
        Nếu người dùng hỏi đích danh nhánh song ngữ (Anh/Nhật/Hàn), giữ nguyên không lọc.
        """
        folded_q = _fold_text(query)
        if any(hint in folded_q for hint in _BILINGUAL_QUERY_HINTS):
            return ranked

        primary: list[RetrievedChunk] = []
        deferred: list[RetrievedChunk] = []
        seen_base_keys: set[tuple[str, str]] = set()

        # Ưu tiên xếp các chunk chuẩn (không phải song ngữ) đứng trước các chunk song ngữ cùng điểm
        non_bilingual: list[RetrievedChunk] = []
        bilingual: list[RetrievedChunk] = []
        for chunk in ranked:
            kb = str(chunk.metadata.get("knowledge_block") or "")
            is_bi = bool(_BILINGUAL_RE.search(kb)) or bool(_BILINGUAL_RE.search(chunk.text[:220]))
            if is_bi and any(_contains_code(chunk.text, code) for code in query_codes):
                bilingual.append(chunk)
            else:
                non_bilingual.append(chunk)

        for chunk in non_bilingual + bilingual:
            matched_codes = tuple(sorted(c for c in query_codes if _contains_code(chunk.text, c)))
            if not matched_codes:
                primary.append(chunk)
                continue
            src = str(chunk.metadata.get("source_file") or "")
            kb = str(chunk.metadata.get("knowledge_block") or "")
            base_kb = re.sub(r"\s+", " ", _BILINGUAL_RE.sub("", kb)).strip().lower()
            dedupe_key = (src, f"{base_kb}::{','.join(matched_codes)}")
            if dedupe_key in seen_base_keys:
                deferred.append(chunk)
            else:
                seen_base_keys.add(dedupe_key)
                primary.append(chunk)

        return primary + deferred

    @staticmethod
    def _apply_source_diversity(
        query: str,
        ranked: list[RetrievedChunk],
        top_k: int,
    ) -> list[RetrievedChunk]:
        """Đảm bảo 1 tài liệu đơn lẻ không chiếm trọn mọi slot khi tài liệu khác THỰC SỰ liên quan.

        Chỉ kéo thêm nguồn khác khi nguồn đó vượt ngưỡng liên quan nghiêm ngặt (cả vector
        similarity lẫn độ liên quan từ khóa) để không kéo nguồn nhiễu vào trích dẫn.
        """
        if len(ranked) <= top_k or top_k < 4:
            return ranked

        top_slice = list(ranked[:top_k])
        primary_sources = {str(c.metadata.get("source_file", "")) for c in top_slice}
        if len(primary_sources) > 1:
            return ranked

        primary_source = next(iter(primary_sources))
        primary_year = str(top_slice[0].metadata.get("year", ""))
        best_vec = max((c.vector_score or 0.0) for c in ranked)
        best_bm25 = max((c.bm25_score or 0.0) for c in top_slice)

        # Ngưỡng nghiêm ngặt chống kéo nhiễu (vd: hỏi đi thi trễ sẽ không kéo file Ngoại ngữ 2018)
        strict_vec_threshold = max(0.68, best_vec - 0.08)
        high_vec_only_threshold = max(0.75, best_vec - 0.05)
        min_bm25_threshold = max(2.0, best_bm25 * 0.25)

        # Bảo vệ các chunk khớp chính xác mã học phần trong câu hỏi (vd: CS2020, AI2013)
        query_codes = _extract_query_codes(query)
        protected_count = 0
        for chunk in top_slice:
            if query_codes and any(_contains_code(chunk.text, code) for code in query_codes):
                protected_count += 1

        max_diverse_slots = min(2, max(0, top_k - max(3, protected_count)))
        if max_diverse_slots == 0:
            return ranked

        alt_candidates: list[RetrievedChunk] = []
        for c in ranked[top_k:]:
            if str(c.metadata.get("source_file", "")) == primary_source:
                continue
            vec_s = c.vector_score or 0.0
            bm25_s = c.bm25_score or 0.0
            is_relevant = (vec_s >= strict_vec_threshold and bm25_s >= min_bm25_threshold) or (
                vec_s >= high_vec_only_threshold
            )
            if is_relevant:
                alt_candidates.append(c)

        if not alt_candidates:
            return ranked

        alt_candidates.sort(
            key=lambda c: (
                1 if str(c.metadata.get("year", "")) != primary_year else 0,
                c.score,
                c.vector_score or 0.0,
            ),
            reverse=True,
        )

        selected_alts: list[RetrievedChunk] = []
        seen_alt_keys: set[tuple[str, str]] = set()
        for cand in alt_candidates:
            doc_type = str(cand.metadata.get("doc_type", ""))
            section = str(cand.metadata.get("section") or cand.metadata.get("article") or "")
            src = str(cand.metadata.get("source_file", ""))
            dedupe_key = (doc_type, section) if section else (src, "")
            if dedupe_key in seen_alt_keys:
                continue
            seen_alt_keys.add(dedupe_key)
            selected_alts.append(cand)
            if len(selected_alts) >= max_diverse_slots:
                break

        if not selected_alts:
            return ranked

        keep_primary = top_k - len(selected_alts)
        return top_slice[:keep_primary] + selected_alts + ranked[top_k:]

    def _expand_split_articles(
        self,
        selected: list[RetrievedChunk],
        max_extra: int = 2,
    ) -> list[RetrievedChunk]:
        """Bổ sung chunk liền kề cùng Điều quy chế nếu Điều đó bị tách thành nhiều chunk.

        Ví dụ: Điều 28 (Xử lý sinh viên vi phạm quy chế thi) bị tách làm 3 chunk; khi truy xuất
        trúng phần đầu của Điều 28, tự động kéo thêm phần còn lại (chứa mức trừ điểm/điểm 0)
        để LLM có đủ ngữ cảnh hoàn chỉnh.
        """
        if not selected or max_extra <= 0:
            return selected

        existing_ids = {c.chunk_id for c in selected}
        extras: list[RetrievedChunk] = []

        for chunk in selected:
            if len(extras) >= max_extra:
                break
            src = str(chunk.metadata.get("source_file") or "").strip()
            article = str(chunk.metadata.get("article") or "").strip()
            if not src or not article:
                continue

            siblings = self._article_groups.get((src, article), [])
            if len(siblings) <= 1:
                continue

            # Lấy các chunk còn thiếu của cùng Điều theo đúng thứ tự chunk_index
            for _c_idx, corpus_idx in siblings:
                if len(extras) >= max_extra:
                    break
                sib_id = self._corpus_ids[corpus_idx]
                if sib_id in existing_ids:
                    continue
                existing_ids.add(sib_id)
                extras.append(
                    RetrievedChunk(
                        chunk_id=sib_id,
                        text=self._corpus_texts[corpus_idx],
                        score=max(0.0, round(chunk.score - 0.0001, 6)),
                        metadata=self._corpus_metas[corpus_idx],
                        vector_score=chunk.vector_score,
                    )
                )

        if not extras:
            return selected

        return selected + extras

    # ---------------------------------------------------------------- internal
    def _search_bm25(
        self,
        query: str,
        top_k: int,
        filters: dict[str, Any] | None = None,
    ) -> list[tuple[str, str, dict[str, Any], float]]:
        if self._bm25 is None or not self._corpus_ids:
            return []
        query_tokens = _tokenize(query)
        if not query_tokens:
            return []

        scores = self._bm25.get_scores(query_tokens)
        scored_indices: list[tuple[int, float]] = []
        for idx, score in enumerate(scores):
            val = float(score)
            if val <= 0.0:
                continue
            if not _matches_filters(self._corpus_metas[idx], filters):
                continue
            scored_indices.append((idx, val))

        scored_indices.sort(key=lambda pair: pair[1], reverse=True)
        return [
            (
                self._corpus_ids[idx],
                self._corpus_texts[idx],
                self._corpus_metas[idx],
                val,
            )
            for idx, val in scored_indices[:top_k]
        ]

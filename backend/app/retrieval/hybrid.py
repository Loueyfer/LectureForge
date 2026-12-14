"""Hybrid multilingual retrieval restricted to the professor's selected lectures.

1. Vector search (pgvector HNSW, cosine on halfvec) with the multilingual embedding model -> cross-lingual.
2. Keyword search (Postgres FTS) per lecture language using that language's text-search config; the query is
   additionally translated into each lecture language (local LLM) so keywords match across languages.
3. Reciprocal Rank Fusion, then local reranking of the top candidates; best chunks returned with sources.
"""

from __future__ import annotations

import logging
import uuid
from collections import OrderedDict
from dataclasses import asdict, dataclass

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.embeddings.base import Embedder, get_embedder, to_pgvector
from app.embeddings.store import halfvec_expr, sql_literal
from app.ingestion.language import detect_language, language_name
from app.llm.base import LLMError, Message
from app.llm.config import RetrievalConfig, get_models_config
from app.llm.router import LLMRouter, get_router
from app.retrieval.rerank import Reranker, get_reranker

log = logging.getLogger(__name__)


@dataclass
class RetrievedChunk:
    chunk_id: uuid.UUID
    lecture_id: uuid.UUID
    lecture_title: str
    page_start: int
    page_end: int
    section_title: str
    content: str
    language: str
    score: float = 0.0
    fused_score: float = 0.0
    vector_rank: int | None = None
    keyword_rank: int | None = None

    def citation(self) -> dict:
        return {
            "chunk_id": str(self.chunk_id),
            "lecture_id": str(self.lecture_id),
            "lecture_title": self.lecture_title,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "section": self.section_title,
            "excerpt": " ".join(self.content.split())[:400],
        }

    def to_dict(self) -> dict:
        d = asdict(self)
        d["chunk_id"], d["lecture_id"] = str(self.chunk_id), str(self.lecture_id)
        return d


class _Translations(BaseModel):
    translations: list[str]


class QueryTranslator:
    def __init__(self, router: LLMRouter, max_cache: int = 512):
        self.router = router
        self._cache: OrderedDict[tuple[str, str], str] = OrderedDict()
        self.max_cache = max_cache

    async def translate(self, query: str, target_lang: str) -> str | None:
        key = (query, target_lang)
        if key in self._cache:
            return self._cache[key]
        try:
            out = await self.router.structured(
                "query_translator",
                [Message("system", "You translate search queries for an academic search engine. Keep technical "
                                   "terms, symbols and formulas; prefer the terminology used in university courses."),
                 Message("user", f"Translate into {language_name(target_lang)}. Return JSON "
                                 f'{{"translations": ["<translation>"]}}.\nQuery: {query}')],
                _Translations, max_tokens=400)
            result = (out.translations or [None])[0]
        except LLMError as e:
            log.info("query translation failed: %s", e)
            return None
        if result:
            self._cache[key] = result
            if len(self._cache) > self.max_cache:
                self._cache.popitem(last=False)
        return result


_translator: QueryTranslator | None = None


def get_translator() -> QueryTranslator:
    global _translator
    if _translator is None:
        _translator = QueryTranslator(get_router())
    return _translator


def set_translator(t: QueryTranslator | None) -> None:
    global _translator
    _translator = t


class HybridRetriever:
    def __init__(self, db: AsyncSession, *, embedder: Embedder | None = None, reranker: Reranker | None = None,
                 translator: QueryTranslator | None = None, cfg: RetrievalConfig | None = None):
        self.db = db
        self.embedder = embedder or get_embedder()
        self.reranker = reranker or get_reranker()
        self.translator = translator if translator is not None else get_translator()
        self.cfg = cfg or get_models_config().retrieval
        self._lang_cache: dict[tuple, list[tuple[str, str]]] = {}

    async def search(self, owner_id: uuid.UUID, lecture_ids: list[uuid.UUID], query: str, *,
                     final_k: int | None = None, rerank: bool = True) -> list[RetrievedChunk]:
        if not lecture_ids or not query.strip():
            return []
        final_k = final_k or self.cfg.final_k
        vec_hits = await self._vector(owner_id, lecture_ids, query)
        kw_hits = await self._keyword(owner_id, lecture_ids, query)

        fused: dict[uuid.UUID, float] = {}
        vrank: dict[uuid.UUID, int] = {}
        krank: dict[uuid.UUID, int] = {}
        for r, cid in enumerate(vec_hits, 1):
            fused[cid] = fused.get(cid, 0) + 1 / (self.cfg.rrf_k + r)
            vrank[cid] = r
        for r, cid in enumerate(kw_hits, 1):
            fused[cid] = fused.get(cid, 0) + 1 / (self.cfg.rrf_k + r)
            krank[cid] = r
        if not fused:
            return []
        cand_ids = sorted(fused, key=lambda c: fused[c], reverse=True)[: self.cfg.rerank_candidates]
        chunks = await self._load(cand_ids)
        for c in chunks:
            c.fused_score = fused[c.chunk_id]
            c.vector_rank, c.keyword_rank = vrank.get(c.chunk_id), krank.get(c.chunk_id)
        chunks.sort(key=lambda c: c.fused_score, reverse=True)
        if rerank and len(chunks) > 1:
            scores = await self.reranker.scores(query, [f"{c.section_title}\n{c.content}" for c in chunks])
            for c, s in zip(chunks, scores, strict=True):
                c.score = float(s)
            chunks.sort(key=lambda c: c.score, reverse=True)
        else:
            for c in chunks:
                c.score = c.fused_score
        return chunks[:final_k]

    # ------------------------------------------------------------------ vector
    async def _vector(self, owner_id: uuid.UUID, lecture_ids: list[uuid.UUID], query: str) -> list[uuid.UUID]:
        model = self.embedder.model_name
        dim = (await self.db.execute(
            text("SELECT dim FROM chunk_embeddings WHERE model = :m AND lecture_id = ANY(:ids) LIMIT 1"),
            {"m": model, "ids": lecture_ids})).scalar()
        if not dim:
            log.warning("no embeddings for model %s in selected lectures (re-embed needed?)", model)
            return []
        qvec = await self.embedder.embed_query(query)
        if len(qvec) != dim:
            log.error("query dim %d != stored dim %d", len(qvec), dim)
            return []
        try:
            async with self.db.begin_nested():
                await self.db.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
                await self.db.execute(text("SET LOCAL hnsw.ef_search = 100"))
        except Exception:  # noqa: BLE001  (older pgvector)
            pass
        expr = halfvec_expr("e.embedding", dim)
        rows = await self.db.execute(
            text(
                f"SELECT e.chunk_id FROM chunk_embeddings e JOIN chunks c ON c.id = e.chunk_id "
                f"WHERE e.model = {sql_literal(model)} AND e.dim = {int(dim)} AND e.lecture_id = ANY(:ids) "
                f"AND c.owner_id = :owner "
                f"ORDER BY {expr} <=> CAST(CAST(:q AS text) AS halfvec({int(dim)})) LIMIT :k"
            ),
            {"ids": lecture_ids, "owner": owner_id, "q": to_pgvector(qvec), "k": self.cfg.vector_k},
        )
        return [r[0] for r in rows.all()]

    # ------------------------------------------------------------------ keyword
    async def _languages(self, lecture_ids: list[uuid.UUID]) -> list[tuple[str, str]]:
        key = tuple(sorted(map(str, lecture_ids)))
        if key not in self._lang_cache:
            rows = await self.db.execute(
                text("SELECT DISTINCT fts_config, language FROM chunks WHERE lecture_id = ANY(:ids)"),
                {"ids": lecture_ids})
            self._lang_cache[key] = [(r[0], r[1]) for r in rows.all()]
        return self._lang_cache[key]

    async def _keyword(self, owner_id: uuid.UUID, lecture_ids: list[uuid.UUID], query: str) -> list[uuid.UUID]:
        langs = await self._languages(lecture_ids)
        if not langs:
            return []
        qlang, qconf = detect_language(query)
        best: dict[uuid.UUID, float] = {}
        for cfg_name, lang in langs:
            variants = [query]
            if self.cfg.translate_queries and self.translator and (lang != qlang or qconf < 0.5):
                tr = await self.translator.translate(query, lang)
                if tr and tr.strip().lower() != query.strip().lower():
                    variants.append(tr)
            for q in variants:
                rows = await self.db.execute(
                    text(
                        "WITH qq AS (SELECT NULLIF(replace(plainto_tsquery(CAST(:cfg AS regconfig), :q)::text, "
                        "' & ', ' | '), '')::tsquery AS q) "
                        "SELECT c.id, ts_rank_cd(c.tsv, qq.q, 32) AS rank FROM chunks c, qq "
                        "WHERE qq.q IS NOT NULL AND c.lecture_id = ANY(:ids) AND c.owner_id = :owner "
                        "AND c.fts_config = CAST(:cfg_name AS text) AND c.tsv @@ qq.q ORDER BY rank DESC LIMIT :k"
                    ),
                    {"cfg": cfg_name, "cfg_name": cfg_name, "q": q, "ids": lecture_ids, "owner": owner_id,
                     "k": self.cfg.keyword_k},
                )
                for cid, rank in rows.all():
                    best[cid] = max(best.get(cid, 0.0), float(rank))
        return sorted(best, key=lambda c: best[c], reverse=True)[: self.cfg.keyword_k]

    async def _load(self, ids: list[uuid.UUID]) -> list[RetrievedChunk]:
        rows = await self.db.execute(
            text(
                "SELECT c.id, c.lecture_id, l.title, c.page_start, c.page_end, c.section_title, c.content, c.language "
                "FROM chunks c JOIN lectures l ON l.id = c.lecture_id WHERE c.id = ANY(:ids)"
            ),
            {"ids": ids},
        )
        return [RetrievedChunk(*r) for r in rows.all()]

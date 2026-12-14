import os
import uuid

import pytest

from app.db.session import session_scope
from app.embeddings.base import HashingEmbedder
from app.llm.config import RetrievalConfig
from app.retrieval.hybrid import HybridRetriever, get_translator
from app.retrieval.rerank import NoopReranker
from tests.conftest import create_course, register, run_jobs, upload
from tests.pdfs import english_pdf, german_pdf


async def _setup(client):
    h = await register(client)
    course = await create_course(client, h)
    en = (await upload(client, h, course["id"], english_pdf(), "en.pdf"))["lecture"]
    de = (await upload(client, h, course["id"], german_pdf(), "de.pdf"))["lecture"]
    await run_jobs()
    me = (await client.get("/api/auth/me", headers=h)).json()
    return h, uuid.UUID(me["id"]), uuid.UUID(en["id"]), uuid.UUID(de["id"])


def _retriever(db, translate=True):
    return HybridRetriever(db, embedder=HashingEmbedder(), reranker=NoopReranker(),
                           translator=get_translator() if translate else None,
                           cfg=RetrievalConfig(vector_k=20, keyword_k=20, final_k=5, translate_queries=translate))


async def test_hybrid_search_returns_sources_and_respects_selection(client):
    _, owner, en, de = await _setup(client)
    async with session_scope() as db:
        hits = await _retriever(db).search(owner, [en], "stochastic gradient descent mini-batch")
        assert hits, "no hits"
        assert all(h.lecture_id == en for h in hits)  # only the selected lecture
        top = hits[0]
        assert top.page_start <= 2 <= top.page_end and "mini-batch" in top.content
        c = top.citation()
        assert c["lecture_title"] == "en" and c["page_start"] <= 2 <= c["page_end"]
        assert top.vector_rank is not None and top.keyword_rank is not None  # both retrievers contributed


async def test_other_professors_chunks_are_invisible(client):
    _, owner, en, _ = await _setup(client)
    async with session_scope() as db:
        hits = await _retriever(db).search(uuid.uuid4(), [en], "gradient descent learning rate")
        assert hits == []


async def test_cross_lingual_keyword_search_via_translation(client, llm):
    """English prompt over German lectures: the query is translated to German for the german FTS config."""
    _, owner, _, de = await _setup(client)
    async with session_scope() as db:
        r = _retriever(db)
        kw = await r._keyword(owner, [de], "learning rate")  # noqa: SLF001
        assert kw, "translated keyword search found nothing"
        hits = await r.search(owner, [de], "learning rate")
        assert hits[0].page_start == 1 and "Lernrate" in hits[0].content
        # without translation the English words do not match the German text
        assert await _retriever(db, translate=False)._keyword(owner, [de], "learning rate") == []  # noqa: SLF001
    assert llm.calls["query_translator"] >= 1


async def test_german_stemming_in_keyword_search(client):
    _, owner, _, de = await _setup(client)
    async with session_scope() as db:
        # "Gewicht" (singular) must match "Gewichte" thanks to the german text-search configuration
        kw = await _retriever(db, translate=False)._keyword(owner, [de], "Gewicht Kettenregel")  # noqa: SLF001
        assert kw


@pytest.mark.models
async def test_cross_lingual_vector_search_with_real_embeddings(client):
    """Requires Ollama with qwen3-embedding (run with: pytest -m models)."""
    from app.embeddings.base import OllamaEmbedder, set_embedder
    from app.llm.config import EmbeddingsConfig

    emb = OllamaEmbedder(EmbeddingsConfig(backend="ollama", model=os.environ.get("EMBED_MODEL", "qwen3-embedding:0.6b"),
                                          query_instruction="Given a search query, retrieve relevant lecture passages"),
                         os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"))
    set_embedder(emb)
    from app.llm.config import get_models_config

    ing = get_models_config().ingestion
    old = ing.chunk_target_chars
    ing.chunk_target_chars = 200  # one chunk per page so page-level ranking is observable
    try:
        _, owner, en, de = await _setup(client)
    finally:
        ing.chunk_target_chars = old
    async with session_scope() as db:
        r = HybridRetriever(db, embedder=emb, reranker=NoopReranker(), translator=None,
                            cfg=RetrievalConfig(vector_k=10, keyword_k=10, final_k=3, translate_queries=False))
        vec = await r._vector(owner, [de], "How does backpropagation compute gradients with the chain rule?")  # noqa: SLF001
        hits = await r._load(vec[:1])  # noqa: SLF001
        assert hits[0].page_start == 2  # German "Backpropagation / Kettenregel" page
        vec = await r._vector(owner, [de], "What happens if the learning rate is too large?")  # noqa: SLF001
        hits = await r._load(vec[:1])  # noqa: SLF001
        assert hits[0].page_start == 1  # "Lernrate ... divergiert"

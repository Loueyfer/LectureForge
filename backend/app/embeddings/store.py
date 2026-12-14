"""Embedding cache + pgvector index management.

Vectors are stored in an un-dimensioned `vector` column together with (model, dim). For every model in
use we create a *partial expression HNSW index* on `embedding::halfvec(dim)` restricted to that model
(halfvec allows HNSW up to 4000 dims, so Qwen3-Embedding-4B's 2560 dims work too).
"""

from __future__ import annotations

import hashlib
import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.embeddings.base import Embedder, content_hash, to_pgvector

log = logging.getLogger(__name__)
_known_indexes: set[str] = set()


def sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def index_name(table: str, model: str, dim: int) -> str:
    return f"ix_{table}_hnsw_{hashlib.md5(f'{model}:{dim}'.encode()).hexdigest()[:10]}"


def halfvec_expr(column: str, dim: int) -> str:
    return f"({column}::halfvec({int(dim)}))"


async def ensure_vector_index(db: AsyncSession, model: str, dim: int, table: str = "chunk_embeddings") -> None:
    if dim > 4000:
        log.warning("dimension %d too large for HNSW; vector search will scan", dim)
        return
    name = index_name(table, model, dim)
    if name in _known_indexes:
        return
    await db.execute(
        text(
            f"CREATE INDEX IF NOT EXISTS {name} ON {table} USING hnsw "
            f"({halfvec_expr('embedding', dim)} halfvec_cosine_ops) "
            f"WHERE model = {sql_literal(model)} AND dim = {int(dim)}"
        )
    )
    _known_indexes.add(name)


async def embed_texts_cached(db: AsyncSession, embedder: Embedder, texts: list[str]) -> list[list[float]]:
    """Embed documents, reusing vectors for identical text already embedded with the same model."""
    if not texts:
        return []
    hashes = [content_hash(t) for t in texts]
    rows = await db.execute(
        text("SELECT content_hash, embedding::text FROM embedding_cache WHERE model = :m AND content_hash = ANY(:h)"),
        {"m": embedder.model_name, "h": list(set(hashes))},
    )
    cached = {h: _parse_vec(v) for h, v in rows.all()}
    missing_idx = [i for i, h in enumerate(hashes) if h not in cached]
    if missing_idx:
        uniq: dict[str, str] = {}
        for i in missing_idx:
            uniq.setdefault(hashes[i], texts[i])
        new_vecs = await embedder.embed_documents(list(uniq.values()))
        for (h, _), v in zip(uniq.items(), new_vecs, strict=True):
            cached[h] = v
            await db.execute(
                text(
                    "INSERT INTO embedding_cache (model, content_hash, dim, embedding) "
                    "VALUES (:m, :h, :d, CAST(CAST(:e AS text) AS vector)) ON CONFLICT DO NOTHING"
                ),
                {"m": embedder.model_name, "h": h, "d": len(v), "e": to_pgvector(v)},
            )
    return [cached[h] for h in hashes]


def _parse_vec(s: str) -> list[float]:
    return [float(x) for x in s.strip("[]").split(",") if x]

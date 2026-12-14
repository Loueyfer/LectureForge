"""Duplicate detection against the professor's question bank and within a generated set.

Embedding similarity first (cheap); borderline pairs are judged by the local LLM ('duplicate' agent)."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import text

from app.agents.schemas import DuplicateJudgement
from app.db.session import session_scope
from app.embeddings.base import cosine, to_pgvector
from app.embeddings.store import embed_texts_cached
from app.llm.base import LLMError, Message

log = logging.getLogger(__name__)


async def _judge(deps, a: str, b: str) -> bool:
    try:
        out = await deps.router.structured("duplicate", [
            Message("system", "You detect duplicate exam questions. Two questions are duplicates if they assess the "
                              "same knowledge in essentially the same way (rewording, other numbers or language do "
                              "not make them different)."),
            Message("user", f"Question 1:\n{a[:2000]}\n\nQuestion 2:\n{b[:2000]}\n\n"
                            'Return JSON {"same": true|false, "reason": "..."}.')], DuplicateJudgement)
        return out.same
    except LLMError as e:
        log.info("duplicate judge failed: %s", e)
        return False


async def find_duplicates(deps, owner_id: uuid.UUID, questions: list[tuple[int, str]]) -> dict[int, dict[str, Any]]:
    if not questions:
        return {}
    hi, lo = deps.mc.pipeline.duplicate_threshold, deps.mc.pipeline.duplicate_check_threshold
    model = deps.embedder.model_name
    async with session_scope() as db:
        vecs = await embed_texts_cached(db, deps.embedder, [q for _, q in questions])
        bank_hits: dict[int, tuple[str, str, float]] = {}
        for (slot, _), v in zip(questions, vecs, strict=True):
            row = (await db.execute(text(
                "SELECT id, question, 1 - (embedding <=> CAST(CAST(:v AS text) AS vector)) AS sim FROM bank_questions "
                "WHERE owner_id = :o AND embedding_model = :m AND embedding IS NOT NULL AND vector_dims(embedding) = :d "
                "ORDER BY embedding <=> CAST(CAST(:v AS text) AS vector) LIMIT 1"),
                {"v": to_pgvector(v), "o": owner_id, "m": model, "d": len(v)})).first()
            if row and row[2] >= lo:
                bank_hits[slot] = (str(row[0]), row[1], float(row[2]))

    out: dict[int, dict[str, Any]] = {}
    for slot, (bid, bq, sim) in bank_hits.items():
        q = dict(questions)[slot]
        if sim >= hi or await _judge(deps, q, bq):
            out[slot] = {"kind": "bank", "bank_question_id": bid, "similarity": round(sim, 3),
                         "question": bq[:300]}
    # within the generated set
    for i in range(len(questions)):
        for j in range(i):
            si, qi = questions[i]
            sj, qj = questions[j]
            if si in out:
                break
            sim = cosine(vecs[i], vecs[j])
            if sim >= hi or (sim >= lo and await _judge(deps, qi, qj)):
                out[si] = {"kind": "internal", "slot": sj, "similarity": round(sim, 3), "question": qj[:300]}
    return out

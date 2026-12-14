"""Coverage map: which lecture topics the generated content covers, partially covers, or misses.

A topic counts as covered when an item cites pages inside the topic's page range and is semantically close,
or when an item is very close semantically (cross-lingual thanks to the multilingual embedding model)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.embeddings.base import Embedder, cosine
from app.embeddings.store import embed_texts_cached
from app.llm.config import get_models_config
from app.models import GenerationItem, Lecture, LectureTopic


def _vec(v: Any) -> list[float]:
    if v is None:
        return []
    if isinstance(v, str):
        return [float(x) for x in v.strip("[]").split(",") if x]
    return [float(x) for x in v]


async def compute_coverage(db: AsyncSession, embedder: Embedder, lecture_ids: list[uuid.UUID],
                           items: list[GenerationItem]) -> dict[str, Any]:
    cfg = get_models_config().pipeline
    lectures = (await db.scalars(select(Lecture).where(Lecture.id.in_(lecture_ids)).order_by(Lecture.position))).all()
    topics = (await db.scalars(select(LectureTopic).where(LectureTopic.lecture_id.in_(lecture_ids))
                               .order_by(LectureTopic.lecture_id, LectureTopic.ordinal))).all()
    # topic vectors (re-embed on the fly if they were made with another model)
    stale = [t for t in topics if t.embedding_model != embedder.model_name or t.embedding is None]
    if stale:
        vecs = await embed_texts_cached(db, embedder, [f"{t.name}: {t.summary}" for t in stale])
        for t, v in zip(stale, vecs, strict=True):
            t.embedding, t.embedding_model = v, embedder.model_name
    tvec = {t.id: _vec(t.embedding) for t in topics}
    texts = [f"{it.topic}\n{it.question}\n{it.answer}"[:2000] for it in items]
    ivecs = await embed_texts_cached(db, embedder, texts) if texts else []

    out_lectures = []
    counts = {"covered": 0, "partial": 0, "missed": 0}
    for lec in lectures:
        ltopics = [t for t in topics if t.lecture_id == lec.id]
        rows = []
        for t in ltopics:
            matches = []
            for it, v in zip(items, ivecs, strict=True):
                sim = cosine(tvec[t.id], v)
                overlap = any(c.get("lecture_id") == str(lec.id) and int(c.get("page_start", 0)) <= t.page_end
                              and int(c.get("page_end", 0)) >= t.page_start for c in (it.citations or []))
                score = sim + (0.12 if overlap else 0.0)
                matches.append((score, sim, overlap, it))
            matches.sort(key=lambda m: m[0], reverse=True)
            best = matches[0] if matches else (0.0, 0.0, False, None)
            _, sim, overlap, _ = best
            # page overlap is weak evidence on its own (a chunk can span several topics), so it only lowers the
            # similarity needed by a small margin
            if sim >= cfg.coverage_covered_threshold or (overlap and sim >= cfg.coverage_covered_threshold - 0.05):
                status = "covered"
            elif sim >= cfg.coverage_partial_threshold or (overlap and sim >= cfg.coverage_partial_threshold - 0.05):
                status = "partial"
            else:
                status = "missed"
            counts[status] += 1
            rows.append({
                "id": str(t.id), "name": t.name, "summary": t.summary, "page_start": t.page_start,
                "page_end": t.page_end, "status": status, "score": round(float(best[0]), 3),
                "items": [{"id": str(m[3].id), "position": m[3].position, "version": m[3].version,
                           "similarity": round(m[1], 3), "question": m[3].question[:160]}
                          for m in matches[:3] if m[1] >= cfg.coverage_partial_threshold or m[2]],
            })
        out_lectures.append({"id": str(lec.id), "title": lec.title, "language": lec.language, "topics": rows})
    total = sum(counts.values())
    return {
        "lectures": out_lectures,
        "summary": {**counts, "total": total,
                    "coverage": round((counts["covered"] + 0.5 * counts["partial"]) / total, 3) if total else 0.0},
        "embedding_model": embedder.model_name,
    }

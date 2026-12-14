"""Shared runtime for the LangGraph agent pipelines: dependencies, state, source registry, helpers."""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig
from sqlalchemy import select

from app.db.session import session_scope
from app.embeddings.base import Embedder, get_embedder
from app.llm.config import ModelsConfig, get_models_config
from app.llm.router import LLMRouter, get_router
from app.models import Chunk, Lecture, LectureTopic
from app.retrieval.hybrid import HybridRetriever, QueryTranslator, RetrievedChunk, get_translator
from app.retrieval.rerank import Reranker, get_reranker
from app.services.jobs import JobContext

log = logging.getLogger(__name__)


class PipelineState(TypedDict, total=False):
    generation_id: str
    owner_id: str
    course_id: str
    content_type: str
    language: str
    prompt: str
    title: str
    options: dict[str, Any]
    lecture_ids: list[str]
    lectures: list[dict[str, Any]]
    blueprint: dict[str, Any]
    sources: dict[str, dict[str, Any]]  # sid -> chunk info
    contexts: dict[int, list[str]]  # slot -> sids
    items: dict[int, dict[str, Any]]  # slot -> current item
    stash: dict[int, dict[str, Any]]  # slot -> last accepted version (restored if a rewrite fails)
    pending: list[int]  # slots generated in the latest round, to be solved/validated
    feedback: dict[int, str]
    attempt: int
    calibration_round: int
    report: dict[str, Any]
    variants: dict[int, list[dict[str, Any]]]
    warnings: list[str]
    sections: list[dict[str, Any]]  # simple content output


@dataclass
class Deps:
    router: LLMRouter
    embedder: Embedder
    reranker: Reranker
    translator: QueryTranslator | None
    mc: ModelsConfig
    ctx: JobContext | None = None
    step_weights: dict[str, tuple[float, float]] = field(default_factory=dict)

    @classmethod
    def default(cls, ctx: JobContext | None = None) -> Deps:
        return cls(router=get_router(), embedder=get_embedder(), reranker=get_reranker(),
                   translator=get_translator(), mc=get_models_config(), ctx=ctx)

    async def step(self, key: str, status: str = "running", detail: str = "", frac: float = 0.0) -> None:
        if self.ctx is None:
            return
        lo, hi = self.step_weights.get(key, (0.0, 1.0))
        p = lo + (hi - lo) * (1.0 if status in ("done", "skipped") else max(0.0, min(1.0, frac)))
        label = next((s["label"] for s in self.ctx.steps if s["key"] == key), key)
        msg = f"{label}… {detail}".strip() if status == "running" else detail
        await self.ctx.step(key, status, detail, progress=p, message=msg)

    async def tick(self, key: str, done: int, total: int, label: str) -> None:
        if self.ctx is None:
            return
        lo, hi = self.step_weights.get(key, (0.0, 1.0))
        for s in self.ctx.steps:
            if s["key"] == key:
                s["detail"] = f"{done}/{total}"
        await self.ctx.update(progress=lo + (hi - lo) * done / max(1, total), message=f"{label} {done}/{total}…")

    def context_budget(self, agent: str) -> int:
        """Characters of source context per call: local models have a much smaller window."""
        spec = self.router.chain(agent)[0][1]
        if spec.provider == "ollama":
            return int((spec.num_ctx or 8192) * 1.6)  # ~40% of the window for sources
        return 60000

    def batch_size(self, agent: str, default: int) -> int:
        return max(1, min(default, 2)) if self.router.primary_provider(agent) == "ollama" else default


def deps_of(config: RunnableConfig) -> Deps:
    return config["configurable"]["deps"]


def set_weights(deps: Deps, steps: list[tuple[str, str, float]]) -> None:
    """steps: (key, label, weight). Defines job steps and progress ranges."""
    total = sum(w for _, _, w in steps) or 1
    acc = 0.0
    for key, _, w in steps:
        deps.step_weights[key] = (acc / total, (acc + w) / total)
        acc += w
    if deps.ctx is not None:
        deps.ctx.define_steps([(k, label) for k, label, _ in steps])


# ------------------------------------------------------------------------------------------ sources
class SourceRegistry:
    """Assigns short citeable IDs (S1, S2, ...) to retrieved chunks."""

    def __init__(self, existing: dict[str, dict[str, Any]] | None = None):
        self.sources: dict[str, dict[str, Any]] = dict(existing or {})
        self._by_chunk = {s["chunk_id"]: sid for sid, s in self.sources.items()}

    def add(self, c: RetrievedChunk) -> str:
        cid = str(c.chunk_id)
        if cid in self._by_chunk:
            return self._by_chunk[cid]
        sid = f"S{len(self.sources) + 1}"
        self.sources[sid] = {
            "sid": sid, "chunk_id": cid, "lecture_id": str(c.lecture_id), "lecture_title": c.lecture_title,
            "page_start": c.page_start, "page_end": c.page_end, "section_title": c.section_title,
            "content": c.content, "language": c.language, "score": round(float(c.score), 4),
        }
        self._by_chunk[cid] = sid
        return sid


def citations_for(source_ids: list[str], sources: dict[str, dict[str, Any]],
                  fallback: list[str] | None = None) -> list[dict[str, Any]]:
    ids = [s.strip().strip("[]") for s in source_ids if s and s.strip().strip("[]") in sources]
    if not ids and fallback:
        ids = [s for s in fallback[:2] if s in sources]
    out, seen = [], set()
    for sid in ids:
        s = sources[sid]
        if s["chunk_id"] in seen:
            continue
        seen.add(s["chunk_id"])
        out.append({
            "source_id": sid, "chunk_id": s["chunk_id"], "lecture_id": s["lecture_id"],
            "lecture_title": s["lecture_title"], "page_start": s["page_start"], "page_end": s["page_end"],
            "section": s.get("section_title", ""), "excerpt": " ".join(s["content"].split())[:500],
        })
    return out


async def retrieve(deps: Deps, owner_id: uuid.UUID, lecture_ids: list[uuid.UUID], queries: list[str],
                   k: int, on_progress=None) -> list[list[RetrievedChunk]]:
    results: list[list[RetrievedChunk]] = []
    async with session_scope() as db:
        r = HybridRetriever(db, embedder=deps.embedder, reranker=deps.reranker, translator=deps.translator,
                            cfg=deps.mc.retrieval)
        for i, q in enumerate(queries, 1):
            results.append(await r.search(owner_id, lecture_ids, q, final_k=k))
            if on_progress:
                await on_progress(i, len(queries))
    return results


async def load_lecture_info(lecture_ids: list[uuid.UUID]) -> list[dict[str, Any]]:
    async with session_scope() as db:
        lecs = (await db.scalars(select(Lecture).where(Lecture.id.in_(lecture_ids))
                                 .order_by(Lecture.position))).all()
        topics = (await db.scalars(select(LectureTopic).where(LectureTopic.lecture_id.in_(lecture_ids))
                                   .order_by(LectureTopic.ordinal))).all()
        out = []
        for lec in lecs:
            ts = [{"name": t.name, "summary": t.summary, "pages": f"{t.page_start}-{t.page_end}"}
                  for t in topics if t.lecture_id == lec.id]
            if not ts:  # fall back to section titles
                titles = (await db.scalars(select(Chunk.section_title).where(Chunk.lecture_id == lec.id)
                                           .order_by(Chunk.ordinal))).all()
                ts = [{"name": t, "summary": "", "pages": ""} for t in dict.fromkeys(x for x in titles if x)][:15]
            out.append({"id": str(lec.id), "title": lec.title, "language": lec.language or "en",
                        "pages": lec.page_count, "topics": ts})
        return out


async def gather_limited(coros, limit: int = 4):
    sem = asyncio.Semaphore(limit)

    async def run(c):
        async with sem:
            return await c

    return await asyncio.gather(*(run(c) for c in coros), return_exceptions=True)


def chunks_of(seq: list, n: int) -> list[list]:
    return [seq[i : i + n] for i in range(0, len(seq), n)]


def option_labels(n: int) -> list[str]:
    return [chr(ord("A") + i) for i in range(n)]


CLOSED_TYPES = {"multiple_choice", "multiple_select", "true_false"}

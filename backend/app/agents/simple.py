"""Simple content pipeline (lecture summary, flashcards, glossary, study guide) — local Qwen end-to-end
by default (agent 'simple' in models.yaml).

    prepare (topics / lecture windows) -> generate -> format
"""

from __future__ import annotations

import logging
import math
import uuid

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, StateGraph
from sqlalchemy import select

from app.agents.core import (
    Deps,
    PipelineState,
    SourceRegistry,
    chunks_of,
    deps_of,
    load_lecture_info,
    retrieve,
)
from app.agents.prompts import FORMAT_RULES, format_sources, language_rule
from app.agents.schemas import FlashcardBatch, GlossaryBatch, StudyGuideBatch, SummaryOut
from app.db.session import session_scope
from app.llm.base import LLMError, Message
from app.models import Chunk, Lecture
from app.retrieval.hybrid import RetrievedChunk

log = logging.getLogger(__name__)

SIMPLE_STEPS = [("prepare", "Preparing material", 10), ("generate", "Writing", 80), ("format", "Formatting", 10)]


async def _lecture_windows(deps: Deps, lecture_ids: list[uuid.UUID], budget: int) -> list[tuple[str, list[RetrievedChunk]]]:
    """All chunks of the selected lectures, in order, grouped into windows that fit the model's context."""
    windows: list[tuple[str, list[RetrievedChunk]]] = []
    async with session_scope() as db:
        lecs = (await db.scalars(select(Lecture).where(Lecture.id.in_(lecture_ids)).order_by(Lecture.position))).all()
        for lec in lecs:
            rows = (await db.scalars(select(Chunk).where(Chunk.lecture_id == lec.id).order_by(Chunk.ordinal))).all()
            cur: list[RetrievedChunk] = []
            size = 0
            for c in rows:
                rc = RetrievedChunk(c.id, c.lecture_id, lec.title, c.page_start, c.page_end, c.section_title,
                                    c.content, c.language)
                if cur and size + len(c.content) > budget:
                    windows.append((lec.title, cur))
                    cur, size = [], 0
                cur.append(rc)
                size += len(c.content) + 80
            if cur:
                windows.append((lec.title, cur))
    return windows


async def prepare_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    ct = state["content_type"]
    await deps.step("prepare", "running")
    lecture_ids = [uuid.UUID(x) for x in state["lecture_ids"]]
    reg = SourceRegistry()
    plan: list[dict] = []
    if ct in ("lecture_summary", "glossary"):
        budget = deps.context_budget("simple")
        for title, win in await _lecture_windows(deps, lecture_ids, budget):
            plan.append({"lecture": title, "sids": [reg.add(c) for c in win]})
    else:  # flashcards, study_guide: topic-driven retrieval
        topics = [(lec["title"], t["name"], t.get("summary", "")) for lec in state["lectures"] for t in lec["topics"]]
        if not topics:
            topics = [(lec["title"], lec["title"], "") for lec in state["lectures"]]
        n = int(state["options"].get("num_items", 10))
        if ct == "study_guide":
            topics = topics[: max(1, n)]
        queries = [f"{name}: {summary}" if summary else name for _, name, summary in topics]

        async def prog(i, total):
            await deps.tick("prepare", i, total, "Retrieving")

        results = await retrieve(deps, uuid.UUID(state["owner_id"]), lecture_ids, queries, k=4, on_progress=prog)
        for (lec_title, name, _), res in zip(topics, results, strict=True):
            plan.append({"lecture": lec_title, "topic": name, "sids": [reg.add(c) for c in res]})
    await deps.step("prepare", "done", f"{len(plan)} part(s), {len(reg.sources)} passages")
    return {"sources": reg.sources, "blueprint": {"parts": plan}}


async def generate_simple_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    ct = state["content_type"]
    parts = state["blueprint"]["parts"]
    sources = state["sources"]
    lang = state["language"]
    n = int(state["options"].get("num_items", 10))
    budget = deps.context_budget("simple")
    prompt_extra = f"\nProfessor's instructions: {state['prompt']}" if state.get("prompt") else ""
    base_sys = ("You are an expert university lecturer creating high-quality study material strictly based on the "
                "given lecture sources (cite them with their [S#] ids). " + FORMAT_RULES + " " + language_rule(lang))
    items: dict[int, dict] = {}
    slot = 0
    await deps.step("generate", "running", f"0/{len(parts)}")

    def src_of(part):
        return format_sources([sources[s] for s in part["sids"] if s in sources], budget)

    if ct == "lecture_summary":
        for i, part in enumerate(parts, 1):
            try:
                out = await deps.router.structured("simple", [
                    Message("system", base_sys),
                    Message("user", f"LECTURE SOURCES ({part['lecture']}):\n{src_of(part)}\n\nWrite a structured "
                                    "summary of this part of the lecture: 2-5 sections, each with a clear heading and "
                                    "concise Markdown content (definitions, key results with formulas, intuition, "
                                    "examples). Return JSON {\"sections\": [{\"heading\", \"content\", \"source_ids\"}]}."
                                    + prompt_extra)], SummaryOut)
                for s in out.sections:
                    slot += 1
                    items[slot] = {"slot": slot, "kind": "section", "item_type": "section", "topic": s.heading,
                                   "question": s.content, "source_ids": s.source_ids or part["sids"][:2],
                                   "points": 0}
            except LLMError as e:
                log.warning("summary part failed: %s", e)
            await deps.tick("generate", i, len(parts), "Summarising")
    elif ct == "glossary":
        per = max(3, math.ceil(n / max(1, len(parts))) + 2)
        seen: set[str] = set()
        for i, part in enumerate(parts, 1):
            try:
                out = await deps.router.structured("simple", [
                    Message("system", base_sys),
                    Message("user", f"LECTURE SOURCES ({part['lecture']}):\n{src_of(part)}\n\nExtract up to {per} key "
                                    "technical terms defined or used centrally in these sources, each with a precise, "
                                    "self-contained definition (1-3 sentences) as used in this lecture. Return JSON "
                                    "{\"terms\": [{\"term\", \"definition\", \"source_ids\"}]}." + prompt_extra)],
                    GlossaryBatch)
                for t in out.terms:
                    key = t.term.strip().lower()
                    if key and key not in seen and len(items) < n:
                        seen.add(key)
                        slot += 1
                        items[slot] = {"slot": slot, "kind": "term", "item_type": "term", "topic": t.term.strip(),
                                       "question": t.term.strip(), "answer": t.definition.strip(),
                                       "source_ids": t.source_ids or part["sids"][:1], "points": 0}
            except LLMError as e:
                log.warning("glossary part failed: %s", e)
            await deps.tick("generate", i, len(parts), "Extracting terms")
        items = dict(sorted(items.items(), key=lambda kv: kv[1]["question"].lower()))
        items = {i: {**v, "slot": i} for i, v in enumerate(items.values(), 1)}
    elif ct == "flashcards":
        per_topic = [n // len(parts) + (1 if i < n % len(parts) else 0) for i in range(len(parts))] if parts else []
        groups = [p for p in zip(parts, per_topic, strict=True) if p[1] > 0]
        for gi, group in enumerate(chunks_of(groups, 2), 1):
            want = sum(k for _, k in group)
            sids = list(dict.fromkeys(s for p, _ in group for s in p["sids"]))
            topics_txt = "; ".join(f"\"{p['topic']}\" ({k} cards)" for p, k in group)
            try:
                out = await deps.router.structured("simple", [
                    Message("system", base_sys),
                    Message("user", f"LECTURE SOURCES:\n{format_sources([sources[s] for s in sids if s in sources], budget)}"
                                    f"\n\nCreate exactly {want} flashcards for these topics: {topics_txt}. Front: a "
                                    "precise question, term or prompt; back: a concise, correct answer (max ~60 "
                                    "words). Mix definitions, concepts, formulas and applications. Return JSON "
                                    "{\"cards\": [{\"front\", \"back\", \"topic\", \"source_ids\"}]}." + prompt_extra)],
                    FlashcardBatch)
                for c in out.cards[:want]:
                    slot += 1
                    items[slot] = {"slot": slot, "kind": "flashcard", "item_type": "flashcard",
                                   "topic": c.topic or group[0][0]["topic"], "question": c.front, "answer": c.back,
                                   "source_ids": c.source_ids or sids[:1], "points": 0}
            except LLMError as e:
                log.warning("flashcards failed: %s", e)
            await deps.tick("generate", gi, math.ceil(len(groups) / 2), "Writing flashcards")
    else:  # study_guide
        for gi, group in enumerate(chunks_of(parts, 2), 1):
            sids = list(dict.fromkeys(s for p in group for s in p["sids"]))
            names = "; ".join(f"\"{p['topic']}\"" for p in group)
            try:
                out = await deps.router.structured("simple", [
                    Message("system", base_sys),
                    Message("user", f"LECTURE SOURCES:\n{format_sources([sources[s] for s in sids if s in sources], budget)}"
                                    f"\n\nWrite one study-guide section for each topic: {names}. Each section: "
                                    "key_points (Markdown bullets: what to know and understand, key formulas), "
                                    "key_terms (list), practice (2 short practice questions with answers), "
                                    "source_ids. Return JSON {\"sections\": [{\"topic\", \"key_points\", \"key_terms\", "
                                    "\"practice\": [{\"question\", \"answer\"}], \"source_ids\"}]}." + prompt_extra)],
                    StudyGuideBatch)
                for s in out.sections:
                    slot += 1
                    items[slot] = {"slot": slot, "kind": "section", "item_type": "study_section", "topic": s.topic,
                                   "question": s.key_points, "key_terms": s.key_terms,
                                   "practice": [p.model_dump() for p in s.practice],
                                   "source_ids": s.source_ids or sids[:2], "points": 0}
            except LLMError as e:
                log.warning("study guide part failed: %s", e)
            await deps.tick("generate", gi, math.ceil(len(parts) / 2), "Writing study guide")
    if not items:
        raise RuntimeError("The model did not produce any content. Check that the local model is available.")
    await deps.step("generate", "done", f"{len(items)} item(s)")
    return {"items": items}


async def format_simple_node(state: PipelineState, config: RunnableConfig) -> dict:
    from app.services.persist import persist_items

    deps = deps_of(config)
    await deps.step("format", "running")
    await persist_items(state)
    await deps.step("format", "done", "Ready for review")
    return {}


def build_simple_graph():
    g = StateGraph(PipelineState)
    g.add_node("prepare", prepare_node)
    g.add_node("generate", generate_simple_node)
    g.add_node("format", format_simple_node)
    g.set_entry_point("prepare")
    g.add_edge("prepare", "generate")
    g.add_edge("generate", "format")
    g.add_edge("format", END)
    return g.compile()


__all__ = ["SIMPLE_STEPS", "build_simple_graph", "load_lecture_info"]

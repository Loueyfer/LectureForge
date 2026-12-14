"""Job handlers: full generation and single-item regeneration."""

from __future__ import annotations

import logging
import uuid
from functools import lru_cache
from typing import Any

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel
from sqlalchemy import select, update

from app.agents.assessment import (
    ASSESSMENT_STEPS,
    build_assessment_graph,
    make_rubrics,
    normalize_item,
    solve_node,
    validate_node,
)
from app.agents.core import Deps, SourceRegistry, citations_for, load_lecture_info, retrieve, set_weights
from app.agents.prompts import BLOOM_GUIDE, CONTENT_TYPES, FORMAT_RULES, ITEM_TYPES, format_sources, language_rule
from app.agents.schemas import GenBatch
from app.agents.simple import SIMPLE_STEPS, build_simple_graph
from app.agents.solutions import SOLUTION_STEPS, build_solutions_graph
from app.db.base import utcnow
from app.db.session import session_scope
from app.llm.base import LLMError, Message
from app.models import Chunk, Generation, GenerationItem, Lecture
from app.retrieval.hybrid import RetrievedChunk
from app.services.jobs import JobContext, job_handler

log = logging.getLogger(__name__)


@lru_cache
def _graph(kind: str):
    return {"assessment": build_assessment_graph, "simple": build_simple_graph,
            "solutions": build_solutions_graph, "rubric": build_solutions_graph}[kind]()


async def _generation_failed(ctx: JobContext, msg: str) -> None:
    async with session_scope() as db:
        await db.execute(update(Generation).where(Generation.id == uuid.UUID(ctx.payload["generation_id"]))
                         .values(status="failed", error=msg[:2000]))


@job_handler("generate", on_failure=_generation_failed)
async def generate_job(ctx: JobContext) -> dict[str, Any]:
    gen_id = uuid.UUID(ctx.payload["generation_id"])
    async with session_scope() as db:
        gen = await db.get(Generation, gen_id)
        if gen is None:
            raise RuntimeError("generation not found")
        gen.status, gen.error = "running", None
        state: dict[str, Any] = {
            "generation_id": str(gen.id), "owner_id": str(gen.owner_id), "course_id": str(gen.course_id),
            "content_type": gen.content_type, "language": gen.language, "prompt": gen.prompt, "title": gen.title,
            "options": dict(gen.options or {}), "lecture_ids": [str(x) for x in gen.lecture_ids],
            "warnings": [], "report": {},
        }
        lecture_ids = list(gen.lecture_ids)
    state["lectures"] = await load_lecture_info(lecture_ids)

    kind = CONTENT_TYPES[state["content_type"]]["kind"]
    deps = Deps.default(ctx)
    if kind == "assessment":
        steps = [s for s in ASSESSMENT_STEPS if s[0] != "variants" or state["content_type"] == "exam_versions"]
    elif kind == "simple":
        steps = SIMPLE_STEPS
    else:
        steps = SOLUTION_STEPS
    set_weights(deps, steps)
    state["report"]["models"] = {a: deps.router.describe(a) for a in deps.mc.agents}
    await ctx.update(stage=steps[0][0], progress=0.01, message="Starting…", force=True)
    await _graph(kind).ainvoke(state, config={"configurable": {"deps": deps}, "recursion_limit": 100})
    return {"generation_id": str(gen_id)}


# ===================================================================================== regenerate one item
class _Rewrite(BaseModel):
    question: str
    answer: str = ""


async def _chunks_by_ids(ids: list[str]) -> list[RetrievedChunk]:
    if not ids:
        return []
    async with session_scope() as db:
        rows = (await db.execute(select(Chunk, Lecture.title).join(Lecture, Lecture.id == Chunk.lecture_id)
                                 .where(Chunk.id.in_([uuid.UUID(x) for x in ids])))).all()
    return [RetrievedChunk(c.id, c.lecture_id, t, c.page_start, c.page_end, c.section_title, c.content, c.language)
            for c, t in rows]


@job_handler("regenerate_item")
async def regenerate_item_job(ctx: JobContext) -> dict[str, Any]:
    item_id = uuid.UUID(ctx.payload["item_id"])
    instruction = (ctx.payload.get("instruction") or "").strip()
    async with session_scope() as db:
        item = await db.get(GenerationItem, item_id)
        if item is None:
            raise RuntimeError("item not found")
        gen = await db.get(Generation, item.generation_id)
        assert gen is not None
        snap = {c: getattr(item, c) for c in ("kind", "item_type", "topic", "question", "options", "answer",
                                              "solution", "points", "difficulty", "bloom_level", "citations",
                                              "rubric", "validation", "status")}
        owner_id, lecture_ids, lang, ct = gen.owner_id, list(gen.lecture_ids), gen.language, gen.content_type

    deps = Deps.default(ctx)
    set_weights(deps, [("retrieve", "Retrieving sources", 15), ("generate", "Rewriting", 45),
                       ("check", "Solving & validating", 30), ("save", "Saving", 10)])
    await deps.step("retrieve", "running")
    reg = SourceRegistry()
    prior = await _chunks_by_ids([c["chunk_id"] for c in snap["citations"] if c.get("chunk_id")])
    res = (await retrieve(deps, owner_id, lecture_ids, [f"{snap['topic']} {snap['question'][:400]} {instruction}"],
                          k=5))[0]
    sids = list(dict.fromkeys([reg.add(c) for c in prior] + [reg.add(c) for c in res]))
    await deps.step("retrieve", "done", f"{len(sids)} passages")
    budget = deps.context_budget("generator")
    src_txt = format_sources([reg.sources[s] for s in sids], budget)
    request = instruction or "Write a better alternative version of this item."

    await deps.step("generate", "running", request[:80])
    new: dict[str, Any]
    if snap["kind"] in ("flashcard", "section", "term"):
        out = await deps.router.structured("simple", [
            Message("system", "You revise study material strictly based on lecture sources. " + FORMAT_RULES + " " +
                    language_rule(lang)),
            Message("user", f"LECTURE SOURCES:\n{src_txt}\n\nCURRENT {snap['kind'].upper()}:\n"
                            f"main text: {snap['question']}\nsecondary text: {snap['answer']}\n\n"
                            f"Professor's request: {request}\nReturn JSON {{\"question\": main text, \"answer\": "
                            "secondary text (empty if not applicable)}.")], _Rewrite)
        new = {"question": out.question, "answer": out.answer, "citations": citations_for(sids[:2], reg.sources)}
        await deps.step("generate", "done")
        await deps.step("check", "skipped")
    else:
        slot = {"slot": 1, "item_type": snap["item_type"], "topic": snap["topic"], "focus": request,
                "difficulty": snap["difficulty"], "bloom_level": snap["bloom_level"], "points": snap["points"]}
        system = (f"You are an expert university instructor revising one item of {CONTENT_TYPES[ct]['desc']}. "
                  "Ground the item strictly in the lecture sources. " + FORMAT_RULES + " " + language_rule(lang) +
                  " " + BLOOM_GUIDE)
        current = {k: snap[k] for k in ("question", "options", "answer", "solution", "difficulty", "bloom_level")}
        state: dict[str, Any] = {}
        for attempt in range(2):
            fb = ""
            if attempt and state.get("feedback"):
                fb = f"\nYour previous rewrite was rejected: {state['feedback'].get(1, '')}"
            user = (f"LECTURE SOURCES:\n{src_txt}\n\nCURRENT ITEM (type {snap['item_type']}: "
                    f"{ITEM_TYPES.get(snap['item_type'], '')}, {snap['points']} points):\n{current}\n\n"
                    f"Professor's request: {request}{fb}\n\nRewrite the item accordingly (keep the item type and "
                    "points; set difficulty and bloom_level to what the new item really is). Return JSON "
                    '{"items": [ {slot: 1, item_type, topic, question, options, answer, solution, points, difficulty, '
                    "bloom_level, source_ids} ]}.")
            out = await deps.router.structured("generator", [Message("system", system), Message("user", user)], GenBatch)
            if not out.items:
                raise LLMError("generator returned no item")
            gi = out.items[0]
            it, probs = normalize_item(gi, slot)
            it["difficulty"], it["bloom_level"] = gi.difficulty, gi.bloom_level
            if not it["source_ids"]:
                it["source_ids"] = sids[:2]
            await deps.step("generate", "done")
            await deps.step("check", "running")
            state = {"items": {1: it}, "pending": [1], "sources": reg.sources, "contexts": {1: sids},
                     "blueprint": {"slots": [slot]}, "attempt": attempt, "stash": {},
                     "report": {"structural_problems": {1: "; ".join(probs)} if probs else {}}, "language": lang}
            cfg = RunnableConfig(configurable={"deps": deps})
            state.update(await solve_node(state, cfg))
            state.update(await validate_node(state, cfg))
            if not state.get("feedback"):
                break
        it = state["items"][1]
        if it.get("status") != "ok":
            it["status"] = "flagged"
        await make_rubrics(deps, {1: it}, lang)
        new = {k: it[k] for k in ("question", "options", "answer", "solution", "difficulty", "bloom_level", "rubric",
                                  "status")}
        new["validation"] = {**it.get("validation", {}), "solver": it.get("solver", {})}
        new["citations"] = citations_for(it["source_ids"], reg.sources, sids)
        await deps.step("check", "done", "passed" if it["status"] == "ok" else "flagged for review")

    await deps.step("save", "running")
    async with session_scope() as db:
        item = await db.get(GenerationItem, item_id)
        if item is None:
            raise RuntimeError("item was deleted")
        hist = list(item.history or [])
        hist.append({"at": utcnow().isoformat(), "instruction": request, "previous": snap})
        from app.services.persist import _humanize_item

        new = _humanize_item(new, reg.sources)
        item.history = hist[-10:]
        for k, v in new.items():
            setattr(item, k, v)
        item.duplicate = {}
    await deps.step("save", "done")
    return {"item_id": str(item_id)}

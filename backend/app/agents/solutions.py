r"""Solutions / answer keys and grading rubrics for given problems (from an existing generation or pasted
into the prompt).

    problems -> retrieve -> solve (worked solutions) -> validate --(retry)--> solve -> rubric -> format
"""

from __future__ import annotations

import logging
import uuid

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, StateGraph
from sqlalchemy import select

from app.agents.assessment import make_rubrics, validate_node
from app.agents.core import PipelineState, SourceRegistry, chunks_of, deps_of, gather_limited, retrieve
from app.agents.prompts import FORMAT_RULES, format_sources, language_rule
from app.agents.schemas import FullSolutionBatch, ProblemList
from app.db.session import session_scope
from app.llm.base import LLMError, Message
from app.models import GenerationItem

log = logging.getLogger(__name__)

SOLUTION_STEPS = [
    ("plan", "Reading the problems", 6), ("retrieve", "Retrieving sources", 10), ("solve", "Writing solutions", 40),
    ("validate", "Validating against sources", 20), ("rubric", "Building rubrics", 18), ("format", "Formatting", 6),
]


async def problems_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    await deps.step("plan", "running")
    items: dict[int, dict] = {}
    src_gen = state["options"].get("source_generation_id")
    if src_gen:
        async with session_scope() as db:
            rows = (await db.scalars(select(GenerationItem).where(
                GenerationItem.generation_id == uuid.UUID(str(src_gen)), GenerationItem.version == "A",
                GenerationItem.kind == "question").order_by(GenerationItem.position))).all()
        for i, r in enumerate(rows, 1):
            items[i] = {"slot": i, "item_type": r.item_type, "topic": r.topic, "question": r.question,
                        "options": r.options, "answer": r.answer, "solution": r.solution, "points": r.points or 1,
                        "difficulty": r.difficulty, "bloom_level": r.bloom_level, "source_ids": [],
                        "prior_citations": r.citations}
    elif state.get("prompt", "").strip():
        try:
            out = await deps.router.structured("planner", [
                Message("system", "Split the text into the individual problems/questions it contains, verbatim "
                                  "(keep sub-parts together with their problem). Detect point values if stated."),
                Message("user", state["prompt"][:20000] + '\n\nReturn JSON {"problems": [{"text", "points"}]}.')],
                ProblemList)
            for i, p in enumerate(out.problems, 1):
                items[i] = {"slot": i, "item_type": "problem", "topic": "", "question": p.text.strip(), "options": [],
                            "answer": "", "solution": "", "points": p.points or 1, "difficulty": "medium",
                            "bloom_level": "apply", "source_ids": []}
        except LLMError as e:
            raise RuntimeError(f"Could not read the problems from the prompt: {e}") from e
    if not items:
        raise RuntimeError("No problems given: choose an existing generation or paste the problems into the prompt.")
    await deps.step("plan", "done", f"{len(items)} problem(s)")
    slots = [{"slot": sl, "topic": it["topic"], "item_type": it["item_type"], "points": it["points"],
              "difficulty": it["difficulty"], "bloom_level": it["bloom_level"], "search_query": it["question"][:400]}
             for sl, it in items.items()]
    return {"items": items, "blueprint": {"slots": slots}, "attempt": 0, "feedback": {}, "stash": {},
            "title": state.get("title")}


async def retrieve_problems_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    items = {int(k): v for k, v in state["items"].items()}
    await deps.step("retrieve", "running")

    async def prog(i, n):
        await deps.tick("retrieve", i, n, "Retrieving")

    order = sorted(items)
    res = await retrieve(deps, uuid.UUID(state["owner_id"]), [uuid.UUID(x) for x in state["lecture_ids"]],
                         [items[sl]["question"][:500] for sl in order], k=5, on_progress=prog)
    reg = SourceRegistry()
    contexts = {sl: [reg.add(c) for c in r] for sl, r in zip(order, res, strict=True)}
    await deps.step("retrieve", "done", f"{len(reg.sources)} passages")
    return {"sources": reg.sources, "contexts": contexts}


async def solve_full_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    items = {int(k): v for k, v in state["items"].items()}
    feedback = {int(k): v for k, v in (state.get("feedback") or {}).items()}
    contexts = {int(k): v for k, v in state["contexts"].items()}
    sources = state["sources"]
    need = sorted(feedback) if feedback else [sl for sl in sorted(items)
                                               if state["content_type"] == "solutions" or not items[sl]["solution"]]
    if not need:
        await deps.step("solve", "skipped", "Existing solutions used")
        return {"pending": [], "feedback": {}}
    await deps.step("solve", "running", f"0/{len(need)}")
    budget = deps.context_budget("solver")
    system = ("You write complete, rigorous model solutions for university problems, grounded in the lecture sources "
              "(use their notation and methods, cite [S#]). Show all steps a grader needs. " + FORMAT_RULES + " "
              + language_rule(state["language"]))
    done = 0

    async def run(batch):
        nonlocal done
        sids = list(dict.fromkeys(s for sl in batch for s in contexts.get(sl, [])))
        probs = []
        for sl in batch:
            it = items[sl]
            opt = "\n".join(f"   {o['label']}) {o['text']}" for o in it.get("options", []))
            fb = f"\n(Previous solution was rejected: {feedback[sl]})" if sl in feedback else ""
            probs.append(f"slot {sl} ({it['points']} pts): {it['question']}" + (f"\n{opt}" if opt else "") + fb)
        try:
            out = await deps.router.structured("solver", [
                Message("system", system),
                Message("user", f"LECTURE SOURCES:\n{format_sources([sources[s] for s in sids if s in sources], budget)}"
                                "\n\nPROBLEMS:\n" + "\n\n".join(probs) +
                                '\n\nReturn JSON {"solutions": [{"slot", "answer", "solution", "source_ids"}]}.')],
                FullSolutionBatch)
            for s in out.solutions:
                if s.slot in items:
                    it = items[s.slot]
                    if it.get("options"):
                        labels = {x.strip().upper() for x in s.answer.replace(",", " ").split() if len(x.strip()) == 1}
                        for o in it["options"]:
                            o["correct"] = o["label"] in labels if labels else o.get("correct", False)
                    it["answer"], it["solution"] = s.answer, s.solution
                    it["source_ids"] = s.source_ids or contexts.get(s.slot, [])[:2]
                    it["solver"] = {"agrees": True, "answer": s.answer}
        except LLMError as e:
            log.warning("solution batch failed: %s", e)
        done += len(batch)
        await deps.tick("solve", done, len(need), "Solving")

    await gather_limited([run(b) for b in chunks_of(need, deps.batch_size("solver", 3))], limit=3)
    await deps.step("solve", "done", f"{len(need)} solution(s)")
    return {"items": items, "pending": need, "feedback": {}}


def after_validate_solutions(state: PipelineState) -> str:
    return "solve" if state.get("feedback") else "rubric"


async def rubric_solutions_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    items = {int(k): v for k, v in state["items"].items()}
    await deps.step("rubric", "running")
    await make_rubrics(deps, items, state["language"])
    for it in items.values():
        if not it.get("source_ids") and it.get("prior_citations"):
            it["citations"] = it["prior_citations"]
    await deps.step("rubric", "done", f"{len(items)} rubric(s)")
    return {"items": items}


async def format_solutions_node(state: PipelineState, config: RunnableConfig) -> dict:
    from app.services.persist import persist_items

    deps = deps_of(config)
    await deps.step("format", "running")
    await persist_items(state)
    await deps.step("format", "done", "Ready for review")
    return {}


def build_solutions_graph():
    g = StateGraph(PipelineState)
    g.add_node("plan", problems_node)
    g.add_node("retrieve", retrieve_problems_node)
    g.add_node("solve", solve_full_node)
    g.add_node("validate", validate_node)
    g.add_node("rubric", rubric_solutions_node)
    g.add_node("format", format_solutions_node)
    g.set_entry_point("plan")
    g.add_edge("plan", "retrieve")
    g.add_edge("retrieve", "solve")
    g.add_edge("solve", "validate")
    g.add_conditional_edges("validate", after_validate_solutions, {"solve": "solve", "rubric": "rubric"})
    g.add_edge("rubric", "format")
    g.add_edge("format", END)
    return g.compile()



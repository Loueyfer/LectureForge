r"""Assessment pipeline (exam, quiz, homework, practice set, equivalent exam versions).

    plan -> retrieve -> generate -> solve -> validate --(failures, retries left)--> generate
                                                     \--> calibrate --(rewrite some)--> generate
                                                                   \--> dedup -> rubric -> variants -> format
"""

from __future__ import annotations

import json
import logging
import math
import random
import re
import uuid
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, StateGraph

from app.agents.core import (
    CLOSED_TYPES,
    Deps,
    PipelineState,
    SourceRegistry,
    chunks_of,
    deps_of,
    gather_limited,
    option_labels,
    retrieve,
)
from app.agents.prompts import (
    BLOOM_GUIDE,
    CONTENT_TYPES,
    FORMAT_RULES,
    ITEM_TYPES,
    format_sources,
    language_rule,
)
from app.agents.schemas import (
    AgreementBatch,
    Blueprint,
    BlueprintSlot,
    CalibrationBatch,
    GenBatch,
    GenItem,
    RubricBatch,
    SolverBatch,
    VariantBatch,
    VerdictBatch,
)
from app.ingestion.language import language_name
from app.llm.base import LLMError, Message

log = logging.getLogger(__name__)

ASSESSMENT_STEPS = [
    ("plan", "Planning", 6),
    ("retrieve", "Retrieving sources", 8),
    ("generate", "Generating", 30),
    ("solve", "Solving independently", 16),
    ("validate", "Validating against sources", 14),
    ("calibrate", "Calibrating difficulty", 6),
    ("dedup", "Checking duplicates", 4),
    ("rubric", "Building rubrics", 7),
    ("variants", "Creating versions", 6),
    ("format", "Formatting", 3),
]


# ======================================================================================== planning
def difficulty_counts(n: int, mix: dict[str, int]) -> dict[str, int]:
    keys = ["easy", "medium", "hard"]
    total = sum(max(0, int(mix.get(k, 0))) for k in keys) or 1
    raw = {k: n * max(0, int(mix.get(k, 0))) / total for k in keys}
    counts = {k: int(math.floor(v)) for k, v in raw.items()}
    for k in sorted(keys, key=lambda k: raw[k] - counts[k], reverse=True)[: n - sum(counts.values())]:
        counts[k] += 1
    return counts


def _default_points(item_type: str, difficulty: str) -> float:
    base = {"true_false": 1, "multiple_choice": 1, "multiple_select": 2, "fill_in_blank": 1, "short_answer": 2,
            "numerical": 3, "long_answer": 5, "problem": 6, "proof": 6, "coding": 6}.get(item_type, 2)
    return float(base * {"easy": 1, "medium": 1.5, "hard": 2}.get(difficulty, 1))


def normalize_blueprint(bp: Blueprint, n: int, types: list[str], counts: dict[str, int],
                        total_points: int | None, fallback_topics: list[str]) -> Blueprint:
    slots = [s.model_copy() for s in bp.slots if s.topic.strip()][:n]
    planned = len(slots)
    i = 0
    while len(slots) < n:
        if planned:  # planner returned too few slots: re-use its topics for other aspects / item types
            src = slots[i % planned]
            slots.append(src.model_copy(update={"focus": f"another aspect of {src.topic}",
                                                "item_type": types[(len(slots)) % len(types)]}))
        else:  # no blueprint at all: spread over the lecture topics and the allowed item types
            topic = fallback_topics[i % len(fallback_topics)] if fallback_topics else "Core concepts"
            slots.append(BlueprintSlot(slot=0, topic=topic, search_query=topic, item_type=types[i % len(types)],
                                       difficulty="medium", bloom_level="understand", points=0))
        i += 1
    for idx, s in enumerate(slots, 1):
        s.slot = idx
        if s.item_type not in types:
            s.item_type = types[(idx - 1) % len(types)]
        if not s.search_query.strip():
            s.search_query = f"{s.topic} {s.focus}".strip()
    # enforce the requested difficulty mix exactly
    have = {k: 0 for k in counts}
    over: list[BlueprintSlot] = []
    for s in slots:
        if have.get(s.difficulty, 0) < counts.get(s.difficulty, 0):
            have[s.difficulty] += 1
        else:
            over.append(s)
    for s in over:
        deficit = next(k for k in ("medium", "easy", "hard") if have[k] < counts[k]) if any(
            have[k] < counts[k] for k in counts) else s.difficulty
        if deficit != s.difficulty:
            s.difficulty = deficit
            # keep Bloom level consistent with the new difficulty
            if deficit == "hard" and s.bloom_level in ("remember", "understand"):
                s.bloom_level = "analyze"
            elif deficit == "easy" and s.bloom_level in ("analyze", "evaluate", "create"):
                s.bloom_level = "understand"
        have[s.difficulty] = have.get(s.difficulty, 0) + 1
    # points
    for s in slots:
        if not s.points or s.points <= 0:
            s.points = _default_points(s.item_type, s.difficulty)
    if total_points:
        cur = sum(s.points for s in slots) or 1
        for s in slots:
            s.points = max(0.5, round(s.points * total_points / cur * 2) / 2)
        diff = total_points - sum(s.points for s in slots)
        if abs(diff) >= 0.5:
            biggest = max(slots, key=lambda s: s.points)
            biggest.points = max(0.5, biggest.points + diff)
    bp.slots = slots
    return bp


async def plan_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    await deps.step("plan", "running", "Designing the blueprint")
    opts = state["options"]
    ct = state["content_type"]
    n_bank = len(opts.get("include_bank_question_ids") or [])
    n = max(1, int(opts.get("num_items", 10)) - n_bank)
    types = list(opts.get("item_types") or CONTENT_TYPES[ct]["default_types"])
    counts = difficulty_counts(n, opts.get("difficulty") or {"easy": 30, "medium": 50, "hard": 20})
    lang = state["language"]
    topics_txt = []
    all_topics: list[str] = []
    for lec in state["lectures"]:
        topics_txt.append(f"Lecture \"{lec['title']}\" ({language_name(lec['language'])}, {lec['pages']} pages):")
        for t in lec["topics"]:
            topics_txt.append(f"  - {t['name']}" + (f" (pp. {t['pages']})" if t.get("pages") else "")
                              + (f": {t['summary']}" if t.get("summary") else ""))
            all_topics.append(t["name"])
    type_desc = "\n".join(f"  - {t}: {ITEM_TYPES.get(t, t)}" for t in types)
    msgs = [
        Message("system", "You are an experienced university professor planning assessments. You produce precise "
                          "blueprints that cover the selected lecture material broadly and fairly. " + BLOOM_GUIDE),
        Message("user", (
            f"Plan {CONTENT_TYPES[ct]['desc']}.\n\n"
            f"Selected lecture material and its topics:\n" + "\n".join(topics_txt) + "\n\n"
            f"Number of items: exactly {n}.\n"
            f"Allowed item types:\n{type_desc}\n"
            f"Difficulty distribution (exact counts): easy={counts['easy']}, medium={counts['medium']}, hard={counts['hard']}.\n"
            + (f"Total points: {opts['total_points']}.\n" if opts.get("total_points") else "")
            + (f"Time available: {opts['duration_minutes']} minutes.\n" if opts.get("duration_minutes") else "")
            + f"Output language for title and instructions: {language_name(lang)}.\n"
            f"Professor's instructions (highest priority): {state.get('prompt') or '(none)'}\n\n"
            "Spread items over the topics (prioritise central topics, avoid two items testing the same fact), mix "
            "Bloom levels in line with difficulty, and give each slot a specific focus and a search query "
            "(keywords that would find the relevant lecture passage; may be in the lecture's language). "
            "Use point values proportional to effort. Return JSON with fields title, instructions, slots[], notes."
        )),
    ]
    warnings = list(state.get("warnings", []))
    try:
        bp = await deps.router.structured("planner", msgs, Blueprint)
    except LLMError as e:
        log.warning("planner failed: %s", e)
        warnings.append("Planner unavailable; used a topic-based default blueprint.")
        bp = Blueprint(title=state.get("title") or CONTENT_TYPES[ct]["label"], slots=[])
    bp = normalize_blueprint(bp, n, types, counts, opts.get("total_points"), all_topics)
    await deps.step("plan", "done", f"{len(bp.slots)} items · {len({s.topic for s in bp.slots})} topics")
    return {"blueprint": bp.model_dump(), "title": state.get("title") or bp.title, "warnings": warnings,
            "attempt": 0, "calibration_round": 0, "feedback": {}, "items": {}, "stash": {}}


# ======================================================================================== retrieval
async def retrieve_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    slots = state["blueprint"]["slots"]
    await deps.step("retrieve", "running", f"0/{len(slots)}")
    queries = [f"{s['search_query']}" if s["search_query"] else f"{s['topic']} {s['focus']}" for s in slots]

    async def prog(i, n):
        await deps.tick("retrieve", i, n, "Retrieving sources")

    results = await retrieve(deps, uuid.UUID(state["owner_id"]), [uuid.UUID(x) for x in state["lecture_ids"]],
                             queries, k=5, on_progress=prog)
    reg = SourceRegistry(state.get("sources"))
    contexts: dict[int, list[str]] = {}
    warnings = list(state.get("warnings", []))
    for s, res in zip(slots, results, strict=True):
        contexts[s["slot"]] = [reg.add(c) for c in res]
        if not res:
            warnings.append(f"No lecture passages found for item {s['slot']} ({s['topic']}).")
    await deps.step("retrieve", "done", f"{len(reg.sources)} passages")
    return {"sources": reg.sources, "contexts": contexts, "warnings": warnings}


# ======================================================================================== generation
def normalize_item(gi: GenItem, slot: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    problems: list[str] = []
    itype = slot["item_type"]
    opts = [o.model_dump() for o in gi.options]
    if itype == "true_false" and len(opts) != 2:
        truth = gi.answer.strip().lower() in ("true", "a", "wahr", "richtig", "vrai", "verdadero")
        opts = [{"label": "A", "text": "True", "correct": truth}, {"label": "B", "text": "False", "correct": not truth}]
    labels = option_labels(len(opts))
    ans_labels = {x.strip().upper() for x in re.split(r"[,;/\s]+", gi.answer) if len(x.strip()) == 1}
    for o, lab in zip(opts, labels, strict=False):
        old = str(o.get("label", "")).strip().upper().rstrip(").:")
        if not any(x["correct"] for x in opts) and old in ans_labels:
            o["correct"] = True
        o["label"] = lab
        o["text"] = re.sub(r"^\s*\(?[A-Ha-h][).:]\s+", "", o["text"]).strip()
    if itype in CLOSED_TYPES:
        correct = [o["label"] for o in opts if o["correct"]]
        if len(opts) < 2:
            problems.append("Closed question without answer options.")
        if not correct:
            problems.append("No option is marked correct.")
        if itype in ("multiple_choice", "true_false") and len(correct) > 1:
            problems.append("Single-choice question has more than one correct option.")
        answer = ", ".join(correct) if correct else gi.answer
    else:
        opts = []
        answer = gi.answer
    if len(gi.question.strip()) < 8:
        problems.append("Question text is missing or too short.")
    item = {
        "slot": slot["slot"], "item_type": itype, "topic": gi.topic or slot["topic"], "question": gi.question.strip(),
        "options": opts, "answer": answer.strip(), "solution": gi.solution.strip(), "points": float(slot["points"]),
        "difficulty": slot["difficulty"], "bloom_level": slot["bloom_level"],
        "source_ids": [s.strip("[] ") for s in gi.source_ids], "validation": {}, "solver": {},
    }
    return item, problems


def _slot_line(s: dict, sids: list[str]) -> str:
    return (f"- slot {s['slot']}: type={s['item_type']} ({ITEM_TYPES.get(s['item_type'], '')}); topic=\"{s['topic']}\"; "
            f"focus=\"{s.get('focus', '')}\"; difficulty={s['difficulty']}; bloom={s['bloom_level']}; "
            f"points={s['points']}; sources: {', '.join(sids) or '(none found - use general course knowledge carefully)'}")


async def generate_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    slots = {s["slot"]: s for s in state["blueprint"]["slots"]}
    feedback: dict[int, str] = {int(k): v for k, v in (state.get("feedback") or {}).items()}
    items = {int(k): v for k, v in (state.get("items") or {}).items()}
    to_gen = sorted(feedback) if items else sorted(slots)
    attempt_label = "" if not items else " (revising)"
    await deps.step("generate", "running", f"0/{len(to_gen)}{attempt_label}")
    ct = state["content_type"]
    sources = state["sources"]
    contexts = {int(k): v for k, v in state["contexts"].items()}
    bsize = deps.batch_size("generator", deps.mc.pipeline.generator_batch_size)
    budget = deps.context_budget("generator")
    system = (
        f"You are an expert university instructor and assessment designer writing {CONTENT_TYPES[ct]['desc']}. "
        "Ground every item strictly in the provided lecture sources: do not introduce facts, definitions, notation "
        "or results that the sources do not support, and use the lecture's notation. Items must be unambiguous, "
        "self-contained and solvable from the lecture content. " + FORMAT_RULES + " " + language_rule(state["language"])
        + " " + BLOOM_GUIDE
    )
    done = 0
    produced: dict[int, dict] = {}
    new_problems: dict[int, list[str]] = {}

    async def run_batch(batch: list[int]) -> None:
        nonlocal done
        sids = list(dict.fromkeys(sid for sl in batch for sid in contexts.get(sl, [])))
        src_txt = format_sources([sources[s] for s in sids if s in sources], budget)
        lines = [_slot_line(slots[sl], contexts.get(sl, [])) for sl in batch]
        regen = []
        for sl in batch:
            if sl in feedback and sl in items:
                prev = items[sl]
                regen.append(f"Slot {sl} — previous version (REJECTED):\n{prev['question'][:1500]}\n"
                             f"Expected answer: {prev['answer'][:500]}\nProblems to fix: {feedback[sl]}")
        user = (
            f"LECTURE SOURCES:\n{src_txt or '(no sources)'}\n\n"
            f"Professor's instructions: {state.get('prompt') or '(none)'}\n\n"
            "Write exactly one item for each blueprint slot below:\n" + "\n".join(lines) + "\n\n"
            + ("Revisions required:\n" + "\n\n".join(regen) + "\n\n" if regen else "")
            + "For every item return: slot, item_type, topic, question, options (closed types only; each with label, "
            "text, correct), answer (final answer; for closed types the correct option label(s)), solution (complete "
            "worked solution / justification), points, difficulty, bloom_level, source_ids (the [S#] sources used). "
            'Return JSON {"items": [...]}.'
        )
        try:
            out = await deps.router.structured("generator", [Message("system", system), Message("user", user)], GenBatch)
            got = {gi.slot: gi for gi in out.items}
        except LLMError as e:
            log.warning("generator batch %s failed: %s", batch, e)
            got = {}
        for sl in batch:
            gi = got.get(sl)
            if gi is None and len(out_items := list(got.values())) == len(batch):  # model renumbered slots
                gi = out_items[batch.index(sl)]
            if gi is None:
                new_problems[sl] = ["The generator did not return this item."]
                continue
            item, probs = normalize_item(gi, slots[sl])
            if not item["source_ids"]:
                item["source_ids"] = contexts.get(sl, [])[:2]
            produced[sl] = item
            if probs:
                new_problems[sl] = probs
        done += len(batch)
        await deps.tick("generate", done, len(to_gen), "Generating")

    await gather_limited([run_batch(b) for b in chunks_of(to_gen, bsize)], limit=4)
    for sl, item in produced.items():
        items[sl] = item
    # structural problems go straight back as feedback in the next validation round
    pre = {sl: "; ".join(p) for sl, p in new_problems.items()}
    await deps.step("generate", "done", f"{len(produced)}/{len(to_gen)} items written")
    return {"items": items, "pending": sorted(produced), "feedback": {}, "report": {
        **(state.get("report") or {}), "structural_problems": pre}}


# ======================================================================================== solver
def _numbers(s: str) -> list[float]:
    out = []
    for m in re.findall(r"-?\d+(?:[.,]\d+)?(?:[eE]-?\d+)?", s.replace("−", "-")):
        try:
            out.append(float(m.replace(",", ".")))
        except ValueError:
            pass
    return out


def numeric_agree(expected: str, got: str, rel: float = 0.02) -> bool | None:
    a, b = _numbers(expected), _numbers(got)
    if not a or not b:
        return None
    x = a[-1]  # the final number of the expected answer is the result
    return any(abs(x - y) <= rel * max(1e-9, abs(x)) + 1e-9 for y in b)


async def solve_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    items = {int(k): v for k, v in state["items"].items()}
    pending = [p for p in state.get("pending", []) if p in items]
    await deps.step("solve", "running", f"0/{len(pending)}")
    sources, contexts = state["sources"], {int(k): v for k, v in state["contexts"].items()}
    bsize = deps.batch_size("solver", 4)
    budget = deps.context_budget("solver")
    system = ("You are a meticulous expert solving university exam questions independently. Use the lecture sources "
              "and sound reasoning. For closed questions select the correct option label(s). Give a concise final "
              "answer. " + FORMAT_RULES)
    solved: dict[int, dict] = {}
    done = 0
    free_form: list[int] = []

    async def run(batch: list[int]) -> None:
        nonlocal done
        sids = list(dict.fromkeys(s for sl in batch for s in items[sl]["source_ids"] + contexts.get(sl, [])[:2]))
        src = format_sources([sources[s] for s in sids if s in sources], budget)
        qs = []
        for sl in batch:
            it = items[sl]
            opt = "\n".join(f"   {o['label']}) {o['text']}" for o in it["options"])
            qs.append(f"slot {sl} [{it['item_type']}]: {it['question']}" + (f"\n{opt}" if opt else ""))
        user = (f"LECTURE SOURCES:\n{src}\n\nSolve each question independently:\n\n" + "\n\n".join(qs) +
                '\n\nReturn JSON {"solutions": [{"slot", "answer", "selected_options", "reasoning"}]}.')
        try:
            out = await deps.router.structured("solver", [Message("system", system), Message("user", user)], SolverBatch)
            for s in out.solutions:
                if s.slot in batch:
                    solved[s.slot] = s.model_dump()
        except LLMError as e:
            log.warning("solver batch failed: %s", e)
        done += len(batch)
        await deps.tick("solve", done, len(pending), "Solving")

    await gather_limited([run(b) for b in chunks_of(pending, bsize)], limit=4)

    for sl in pending:
        it = items[sl]
        sol = solved.get(sl)
        if sol is None:
            it["solver"] = {"answer": "", "agrees": None, "explanation": "Solver unavailable"}
            continue
        agrees: bool | None = None
        if it["item_type"] in CLOSED_TYPES:
            expected = {o["label"] for o in it["options"] if o["correct"]}
            got = {x.strip().upper()[:1] for x in sol["selected_options"] if x.strip()}
            if not got:
                got = {x for x in re.findall(r"\b([A-H])\b", sol["answer"].upper())}
            agrees = expected == got
        elif it["item_type"] == "numerical":
            agrees = numeric_agree(it["answer"], sol["answer"])
        if agrees is None:
            free_form.append(sl)
        it["solver"] = {"answer": sol["answer"][:2000], "reasoning": sol.get("reasoning", "")[:2000], "agrees": agrees,
                        "explanation": ""}

    if free_form:
        for batch in chunks_of(free_form, 6):
            pairs = "\n\n".join(
                f"slot {sl}: QUESTION: {items[sl]['question'][:1500]}\nEXPECTED: {items[sl]['answer'][:1200]}\n"
                f"INDEPENDENT: {items[sl]['solver']['answer'][:1200]}" for sl in batch)
            try:
                out = await deps.router.structured("solver", [
                    Message("system", "You compare an expected answer key with an independently derived answer. They "
                                      "agree if they are substantively equivalent (same result/key points; wording, "
                                      "form and language may differ)."),
                    Message("user", pairs + '\n\nReturn JSON {"results": [{"slot", "agrees", "explanation"}]}.')],
                    AgreementBatch)
                for r in out.results:
                    if r.slot in items:
                        items[r.slot]["solver"]["agrees"] = r.agrees
                        items[r.slot]["solver"]["explanation"] = r.explanation[:1000]
            except LLMError as e:
                log.warning("agreement check failed: %s", e)
    agreed = sum(1 for sl in pending if items[sl]["solver"].get("agrees"))
    await deps.step("solve", "done", f"{agreed}/{len(pending)} confirmed")
    return {"items": items}


# ======================================================================================== validator
async def validate_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    items = {int(k): v for k, v in state["items"].items()}
    pending = [p for p in state.get("pending", []) if p in items]
    slots_all = [s["slot"] for s in state["blueprint"]["slots"]]
    structural = {int(k): v for k, v in (state.get("report") or {}).get("structural_problems", {}).items()}
    missing = [sl for sl in slots_all if sl not in items]
    await deps.step("validate", "running", f"0/{len(pending)}")
    sources = state["sources"]
    bsize = deps.batch_size("validator", deps.mc.pipeline.validator_batch_size)
    budget = deps.context_budget("validator")
    verdicts: dict[int, dict] = {}
    done = 0
    system = ("You are a strict reviewer of university assessment items. For each item decide: grounded (every fact, "
              "definition and result needed is supported by the cited lecture sources), correct (the answer key and "
              "solution are right), clear (well-posed, unambiguous; for single-choice exactly one option is "
              "correct). List concrete issues and a short suggestion. Be strict about grounding but do not reject "
              "items for minor style issues.")

    async def run(batch: list[int]) -> None:
        nonlocal done
        blocks = []
        sids = list(dict.fromkeys(s for sl in batch for s in items[sl]["source_ids"]))
        src = format_sources([sources[s] for s in sids if s in sources], budget)
        for sl in batch:
            it = items[sl]
            slv = it.get("solver", {})
            note = ""
            if slv.get("agrees") is False:
                note = f"\nNOTE: an independent solver answered differently: {slv.get('answer', '')[:600]}"
            blocks.append(json.dumps({"slot": sl, "type": it["item_type"], "question": it["question"],
                                      "options": it["options"], "answer": it["answer"],
                                      "solution": it["solution"][:3000], "cited_sources": it["source_ids"]},
                                     ensure_ascii=False) + note)
        user = (f"LECTURE SOURCES:\n{src}\n\nITEMS:\n" + "\n\n".join(blocks) +
                '\n\nReturn JSON {"verdicts": [{"slot", "grounded", "correct", "clear", "issues", "suggestion"}]}.')
        try:
            out = await deps.router.structured("validator", [Message("system", system), Message("user", user)],
                                               VerdictBatch)
            for v in out.verdicts:
                if v.slot in batch:
                    verdicts[v.slot] = v.model_dump()
        except LLMError as e:
            log.warning("validator batch failed: %s", e)
        done += len(batch)
        await deps.tick("validate", done, len(pending), "Validating")

    await gather_limited([run(b) for b in chunks_of(pending, bsize)], limit=4)

    feedback: dict[int, str] = {}
    max_retries = deps.mc.pipeline.max_generator_retries
    attempt = int(state.get("attempt", 0))
    stash = {int(k): v for k, v in (state.get("stash") or {}).items()}
    passed = 0
    for sl in pending:
        it = items[sl]
        v = verdicts.get(sl)
        solver_ok = it.get("solver", {}).get("agrees")
        issues: list[str] = []
        if sl in structural:
            issues.append(structural[sl])
        if v is None:
            ok = not issues  # validator unavailable: do not block, but flag
            it["validation"] = {"grounded": None, "correct": None, "clear": None, "issues": issues or
                                ["Validator unavailable; please review manually."], "solver_agrees": solver_ok}
        else:
            issues += v["issues"]
            ok = v["grounded"] and v["correct"] and not structural.get(sl)
            if solver_ok is False and not (v["correct"] and v["clear"]):
                ok = False
                issues.append("Independent solver reached a different answer.")
            if not v["clear"] and it["item_type"] in CLOSED_TYPES:
                ok = False
            it["validation"] = {"grounded": v["grounded"], "correct": v["correct"], "clear": v["clear"],
                                "issues": issues, "suggestion": v.get("suggestion", ""), "solver_agrees": solver_ok}
        it["validation"]["attempts"] = attempt + 1
        if ok:
            passed += 1
            it["status"] = "ok" if solver_ok is not False else "flagged"
            stash.pop(sl, None)
        elif attempt < max_retries:
            feedback[sl] = "; ".join(issues) + (f" Suggestion: {v['suggestion']}" if v and v.get("suggestion") else "")
        elif sl in stash:  # a calibration rewrite failed: keep the previously accepted version
            items[sl] = stash.pop(sl)
        else:
            it["status"] = "flagged"
    for sl in missing:
        if attempt < max_retries:
            feedback[sl] = "The item was missing; write it."
            items.setdefault(sl, {"slot": sl, "question": "", "answer": "", "options": [], "item_type": "short_answer",
                                  "source_ids": [], "validation": {}, "solver": {}})
    await deps.step("validate", "done" if not feedback else "running",
                    f"{passed}/{len(pending)} passed" + (f" · {len(feedback)} sent back" if feedback else ""))
    rep = dict(state.get("report") or {})
    rep.pop("structural_problems", None)
    rep.setdefault("validation_rounds", []).append({"attempt": attempt + 1, "checked": len(pending), "passed": passed,
                                                    "sent_back": len(feedback)})
    # drop placeholder items that never got generated
    items = {k: v for k, v in items.items() if v.get("question")} if not feedback else items
    return {"items": items, "feedback": feedback, "attempt": attempt + 1 if feedback else attempt, "stash": stash,
            "report": rep}


def after_validate(state: PipelineState) -> str:
    return "generate" if state.get("feedback") else "calibrate"


# ======================================================================================== calibrator
async def calibrate_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    items = {int(k): v for k, v in state["items"].items()}
    slots = {s["slot"]: s for s in state["blueprint"]["slots"]}
    await deps.step("calibrate", "running", "Classifying difficulty and Bloom level")
    classified: dict[int, dict] = {}
    for batch in chunks_of(sorted(items), 10):
        text_ = "\n\n".join(f"slot {sl} [{items[sl]['item_type']}, {items[sl]['points']} pts]: {items[sl]['question'][:1200]}"
                            f"\nAnswer: {items[sl]['answer'][:300]}" for sl in batch)
        try:
            out = await deps.router.structured("calibrator", [
                Message("system", "You calibrate the cognitive demand of university assessment items. " + BLOOM_GUIDE),
                Message("user", "Classify each item's difficulty (easy/medium/hard) and Bloom level for a typical "
                                "student who attended the lecture.\n\n" + text_ +
                                '\n\nReturn JSON {"items": [{"slot", "difficulty", "bloom_level", "rationale"}]}.')],
                CalibrationBatch)
            for c in out.items:
                if c.slot in items:
                    classified[c.slot] = c.model_dump()
        except LLMError as e:
            log.warning("calibrator failed: %s", e)
    mismatched = [sl for sl, c in classified.items() if sl in slots and c["difficulty"] != slots[sl]["difficulty"]]
    rnd = int(state.get("calibration_round", 0))
    max_rounds = deps.mc.pipeline.max_calibration_rounds
    n = len(items)
    if classified and rnd < max_rounds and len(mismatched) > max(1, round(0.2 * n)):
        chosen = mismatched[: max(1, math.ceil(n / 3))]
        feedback = {}
        stash = {int(k): v for k, v in (state.get("stash") or {}).items()}
        for sl in chosen:
            c, s = classified[sl], slots[sl]
            direction = "harder (multi-step, transfer to a new situation, non-routine)" if \
                ["easy", "medium", "hard"].index(s["difficulty"]) > ["easy", "medium", "hard"].index(c["difficulty"]) \
                else "easier (more direct, fewer steps)"
            feedback[sl] = (f"Difficulty calibration: judged {c['difficulty']} / Bloom '{c['bloom_level']}', but the "
                            f"blueprint requires {s['difficulty']} / Bloom '{s['bloom_level']}'. Rewrite it {direction} "
                            "while keeping topic and grounding.")
            stash[sl] = items[sl]
        await deps.step("calibrate", "running", f"Rebalancing {len(chosen)} item(s)")
        max_retries = deps.mc.pipeline.max_generator_retries
        return {"feedback": feedback, "stash": stash, "calibration_round": rnd + 1,
                "attempt": max(0, max_retries - 1)}

    # finalise: record honest labels
    target = {"easy": 0, "medium": 0, "hard": 0}
    actual = {"easy": 0, "medium": 0, "hard": 0}
    bloom: dict[str, int] = {}
    for sl, it in items.items():
        target[slots.get(sl, {}).get("difficulty", it.get("difficulty", "medium"))] += 1
        c = classified.get(sl)
        if c:
            it["difficulty"], it["bloom_level"] = c["difficulty"], c["bloom_level"]
            it["calibration"] = c.get("rationale", "")[:500]
        actual[it["difficulty"]] = actual.get(it["difficulty"], 0) + 1
        bloom[it["bloom_level"]] = bloom.get(it["bloom_level"], 0) + 1
    rep = dict(state.get("report") or {})
    rep["calibration"] = {"target": target, "actual": actual, "bloom": bloom, "rounds": rnd}
    await deps.step("calibrate", "done", " · ".join(f"{k} {actual[k]}/{target[k]}" for k in target))
    return {"items": items, "report": rep, "feedback": {}}


def after_calibrate(state: PipelineState) -> str:
    return "generate" if state.get("feedback") else "dedup"


# ======================================================================================== duplicates
async def dedup_node(state: PipelineState, config: RunnableConfig) -> dict:
    from app.services.dedup import find_duplicates

    deps = deps_of(config)
    items = {int(k): v for k, v in state["items"].items()}
    await deps.step("dedup", "running", "Comparing with your question bank")
    dups = await find_duplicates(deps, uuid.UUID(state["owner_id"]),
                                 [(sl, items[sl]["question"]) for sl in sorted(items)])
    for sl, d in dups.items():
        items[sl]["duplicate"] = d
    await deps.step("dedup", "done", f"{len(dups)} possible duplicate(s)")
    return {"items": items}


# ======================================================================================== rubric
def closed_rubric(it: dict) -> list[dict]:
    return [{"criterion": "Correct option(s) selected", "points": it["points"],
             "description": f"Correct: {it['answer']}. No partial credit unless stated otherwise."}]


def _fit_points(criteria: list[dict], total: float) -> list[dict]:
    s = sum(max(0.0, float(c.get("points", 0))) for c in criteria)
    if not criteria:
        return criteria
    if s <= 0:
        each = round(total / len(criteria) * 2) / 2
        for c in criteria:
            c["points"] = each
    elif abs(s - total) > 1e-6:
        for c in criteria:
            c["points"] = round(float(c["points"]) * total / s * 2) / 2
    diff = total - sum(c["points"] for c in criteria)
    if abs(diff) >= 0.25:
        criteria[-1]["points"] = round((criteria[-1]["points"] + diff) * 2) / 2
    return criteria


async def make_rubrics(deps: Deps, items: dict[int, dict], language: str) -> None:
    open_slots = [sl for sl, it in items.items() if it["item_type"] not in CLOSED_TYPES]
    for sl, it in items.items():
        if it["item_type"] in CLOSED_TYPES:
            it["rubric"] = closed_rubric(it)
    for batch in chunks_of(open_slots, deps.batch_size("rubric", 5)):
        text_ = "\n\n".join(json.dumps({"slot": sl, "question": items[sl]["question"][:2000],
                                        "solution": items[sl]["solution"][:3000] or items[sl]["answer"],
                                        "points": items[sl]["points"]}, ensure_ascii=False) for sl in batch)
        try:
            out = await deps.router.structured("rubric", [
                Message("system", "You write analytic grading rubrics for university assessments, derived from the "
                                  "model solution. Each criterion is observable, awards partial credit for key steps, "
                                  "and the criterion points sum exactly to the item's points. " + language_rule(language)),
                Message("user", text_ + '\n\nReturn JSON {"rubrics": [{"slot", "criteria": [{"criterion", "points", '
                                        '"description"}]}]}.')], RubricBatch)
            for r in out.rubrics:
                if r.slot in items:
                    items[r.slot]["rubric"] = _fit_points([c.model_dump() for c in r.criteria], items[r.slot]["points"])
        except LLMError as e:
            log.warning("rubric agent failed: %s", e)
    for sl in open_slots:
        items[sl].setdefault("rubric", [{"criterion": "Complete and correct answer", "points": items[sl]["points"],
                                         "description": "See model solution."}])


async def rubric_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    items = {int(k): v for k, v in state["items"].items()}
    await deps.step("rubric", "running", f"{len(items)} items")
    await make_rubrics(deps, items, state["language"])
    await deps.step("rubric", "done", "Grading criteria ready")
    return {"items": items}


# ======================================================================================== variants
def shuffle_options(it: dict, seed: str) -> dict:
    if it["item_type"] not in ("multiple_choice", "multiple_select") or len(it["options"]) < 3:
        return it
    rnd = random.Random(seed)
    opts = [dict(o) for o in it["options"]]
    rnd.shuffle(opts)
    for o, lab in zip(opts, option_labels(len(opts)), strict=True):
        o["label"] = lab
    it = dict(it)
    it["options"] = opts
    it["answer"] = ", ".join(o["label"] for o in opts if o["correct"])
    return it


async def variants_node(state: PipelineState, config: RunnableConfig) -> dict:
    deps = deps_of(config)
    if state["content_type"] != "exam_versions":
        await deps.step("variants", "skipped", "Single version")
        return {}
    items = {int(k): v for k, v in state["items"].items()}
    n_versions = int(state["options"].get("num_versions", 2))
    versions = option_labels(n_versions)[1:]
    await deps.step("variants", "running", f"Versions {', '.join(versions)}")
    sources = state["sources"]
    budget = deps.context_budget("variants")
    variants: dict[int, list[dict]] = {}
    slots_sorted = sorted(items)
    done = 0
    for batch in chunks_of(slots_sorted, deps.batch_size("variants", 3)):
        sids = list(dict.fromkeys(s for sl in batch for s in items[sl]["source_ids"]))
        src = format_sources([sources[s] for s in sids if s in sources], budget)
        text_ = "\n\n".join(json.dumps({k: items[sl][k] for k in ("slot", "item_type", "question", "options", "answer",
                                                                   "solution", "points", "difficulty")},
                                       ensure_ascii=False) for sl in batch)
        try:
            out = await deps.router.structured("variants", [
                Message("system", "You create EQUIVALENT exam versions: each variant tests the same concept, skill, "
                                  "difficulty and Bloom level with the same item type and points, but uses different "
                                  "numbers, examples, scenarios or wording so that copying between versions does not "
                                  "help. Variants must be fully correct and grounded in the sources. " + FORMAT_RULES +
                                  " " + language_rule(state["language"])),
                Message("user", f"LECTURE SOURCES:\n{src}\n\nORIGINAL ITEMS (version A):\n{text_}\n\n"
                                f"Create versions {', '.join(versions)} for every item. Return JSON "
                                '{"items": [{"slot", "variants": [{"version", "question", "options", "answer", '
                                '"solution"}]}]}.')], VariantBatch)
            for iv in out.items:
                if iv.slot in items:
                    variants[iv.slot] = [v.model_dump() for v in iv.variants]
        except LLMError as e:
            log.warning("variant agent failed: %s", e)
        done += len(batch)
        await deps.tick("variants", done, len(slots_sorted), "Creating versions")

    result: dict[int, list[dict]] = {}
    flagged = 0
    for sl in slots_sorted:
        base = items[sl]
        by_v = {v["version"].strip().upper()[:1]: v for v in variants.get(sl, [])}
        lst = []
        for i, ver in enumerate(versions):
            v = by_v.get(ver) or (variants.get(sl, [])[i] if i < len(variants.get(sl, [])) else None)
            if v is None:  # fall back to a shuffled copy of version A
                cp = shuffle_options(dict(base), f"{ver}-{sl}")
                cp["validation"] = {**base.get("validation", {}), "issues": ["Variant generation failed; shuffled copy of version A."]}
                cp["status"] = "flagged"
                flagged += 1
                lst.append(cp)
                continue
            gi = GenItem(slot=sl, item_type=base["item_type"], topic=base["topic"], question=v["question"],
                         options=v.get("options") or [], answer=v["answer"], solution=v.get("solution", ""),
                         points=base["points"], difficulty=base["difficulty"], bloom_level=base["bloom_level"],
                         source_ids=base["source_ids"])
            vit, probs = normalize_item(gi, {"slot": sl, "item_type": base["item_type"], "topic": base["topic"],
                                             "points": base["points"], "difficulty": base["difficulty"],
                                             "bloom_level": base["bloom_level"]})
            vit = shuffle_options(vit, f"{ver}-{sl}")
            vit["rubric"] = _fit_points([dict(c) for c in base.get("rubric", [])], base["points"]) if \
                base["item_type"] not in CLOSED_TYPES else closed_rubric(vit)
            vit["validation"] = {"issues": probs, "variant_of": "A"}
            vit["status"] = "flagged" if probs else "ok"
            flagged += bool(probs)
            lst.append(vit)
        result[sl] = lst
    await deps.step("variants", "done", f"{len(versions)} extra version(s)" + (f" · {flagged} flagged" if flagged else ""))
    return {"variants": result}


# ======================================================================================== formatter
async def format_node(state: PipelineState, config: RunnableConfig) -> dict:
    from app.services.persist import persist_items

    deps = deps_of(config)
    await deps.step("format", "running", "Saving")
    await persist_items(state)
    await deps.step("format", "done", "Ready for review")
    return {}


def build_assessment_graph():
    g = StateGraph(PipelineState)
    for name, fn in [("plan", plan_node), ("retrieve", retrieve_node), ("generate", generate_node),
                     ("solve", solve_node), ("validate", validate_node), ("calibrate", calibrate_node),
                     ("dedup", dedup_node), ("rubric", rubric_node), ("variants", variants_node),
                     ("format", format_node)]:
        g.add_node(name, fn)
    g.set_entry_point("plan")
    g.add_edge("plan", "retrieve")
    g.add_edge("retrieve", "generate")
    g.add_edge("generate", "solve")
    g.add_edge("solve", "validate")
    g.add_conditional_edges("validate", after_validate, {"generate": "generate", "calibrate": "calibrate"})
    g.add_conditional_edges("calibrate", after_calibrate, {"generate": "generate", "dedup": "dedup"})
    g.add_edge("dedup", "rubric")
    g.add_edge("rubric", "variants")
    g.add_edge("variants", "format")
    g.add_edge("format", END)
    return g.compile()

"""Formatter: turns pipeline state into structured GenerationItem rows (the PDF is rendered from these)."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import delete, select

from app.agents.core import citations_for
from app.db.session import session_scope
from app.models import BankQuestion, Generation, GenerationItem


_SID = re.compile(r"\s?[\[(]?\b(?:sources?\s+)?(S\d+(?:\s*,\s*S\d+)*)\b[\])]?", re.I)


def humanize_sources(text: str, sources: dict) -> str:
    """Replace internal source ids ([S3], (S1, S2)) with readable citations: (Lecture title, p. 4)."""
    if not text or not sources:
        return text

    def repl(m: re.Match[str]) -> str:
        ids = [x.strip().upper() for x in m.group(1).split(",")]
        known = [sources[i] for i in ids if i in sources]
        if not known:
            return m.group(0)
        parts = []
        for s in known:
            pages = f"p. {s['page_start']}" if s["page_start"] == s["page_end"] else f"pp. {s['page_start']}–{s['page_end']}"
            label = f"{s['lecture_title']}, {pages}"
            if label not in parts:
                parts.append(label)
        return " (" + "; ".join(parts) + ")"

    return _SID.sub(repl, text)


_GREEK = ("alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|vartheta|iota|kappa|lambda|mu|nu|xi|pi|rho|"
          "sigma|tau|upsilon|phi|varphi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Phi|Psi|Omega|"
          "nabla|partial|infty|sum|prod|int|sqrt|frac|cdot|times|leq|geq|neq|approx|sim|ell|hat|tilde|bar|vec|"
          "mathbb|mathcal|mathrm|log|exp|sin|cos|tan|min|max|arg")
_BARE_CMD = re.compile(rf"(?<![\\A-Za-z])({_GREEK})(?![A-Za-z])")
_MATH = re.compile(r"(\$\$.+?\$\$|\$[^$\n]+?\$)", re.S)


def fix_math(text: str) -> str:
    """Local models sometimes write `$theta_t$` instead of `$\\theta_t$`: add the missing backslashes inside
    math segments only (prose is untouched)."""
    if not text or "$" not in text:
        return text
    return _MATH.sub(lambda m: _BARE_CMD.sub(r"\\\1", m.group(0)), text)


def _humanize_item(it: dict[str, Any], sources: dict) -> dict[str, Any]:
    it = dict(it)
    for k in ("question", "answer", "solution"):
        if isinstance(it.get(k), str):
            it[k] = fix_math(humanize_sources(it[k], sources))
    if it.get("options"):
        it["options"] = [{**o, "text": fix_math(humanize_sources(o.get("text", ""), sources))}
                         for o in it["options"]]
    return it


def _row(gen_id: uuid.UUID, it: dict[str, Any], position: int, version: str, sources: dict,
         fallback_sids: list[str]) -> GenerationItem:
    it = _humanize_item(it, sources)
    return GenerationItem(
        generation_id=gen_id, position=position, version=version, group_key=f"q{it.get('slot', position)}",
        kind=it.get("kind", "question"), item_type=it.get("item_type", "short_answer"), topic=(it.get("topic") or "")[:300],
        question=it.get("question", ""), options=it.get("options", []), answer=it.get("answer", ""),
        solution=it.get("solution", ""), points=float(it.get("points", 0) or 0),
        difficulty=it.get("difficulty", "medium"), bloom_level=it.get("bloom_level", "understand"),
        citations=it.get("citations") or citations_for(it.get("source_ids", []), sources, fallback_sids),
        validation={**(it.get("validation") or {}), **({"solver": it["solver"]} if it.get("solver") else {})},
        rubric=it.get("rubric", []), duplicate=it.get("duplicate", {}), status=it.get("status", "ok"),
        extra={k: it[k] for k in ("calibration", "key_terms", "practice") if k in it},
    )


async def persist_items(state: dict[str, Any]) -> None:
    gen_id = uuid.UUID(state["generation_id"])
    sources = state.get("sources", {})
    contexts = {int(k): v for k, v in (state.get("contexts") or {}).items()}
    items = {int(k): v for k, v in (state.get("items") or {}).items()}
    variants = {int(k): v for k, v in (state.get("variants") or {}).items()}
    async with session_scope() as db:
        gen = await db.get(Generation, gen_id)
        if gen is None:
            return
        await db.execute(delete(GenerationItem).where(GenerationItem.generation_id == gen_id))
        pos = 0
        ordered = sorted(items)
        for sl in ordered:
            pos += 1
            db.add(_row(gen_id, items[sl], pos, "A", sources, contexts.get(sl, [])))
        # questions re-used from the bank
        bank_ids = [uuid.UUID(str(x)) for x in (state.get("options") or {}).get("include_bank_question_ids") or []]
        bank_rows = []
        if bank_ids:
            bank_rows = (await db.scalars(select(BankQuestion).where(BankQuestion.id.in_(bank_ids),
                                                                     BankQuestion.owner_id == gen.owner_id))).all()
            for bq in bank_rows:
                pos += 1
                bq.times_used += 1
                db.add(GenerationItem(
                    generation_id=gen_id, position=pos, version="A", group_key=f"bank-{bq.id}", kind="question",
                    item_type=bq.item_type, topic=bq.topic, question=bq.question, options=bq.options,
                    answer=bq.answer, solution=bq.solution, points=bq.points, difficulty=bq.difficulty,
                    bloom_level=bq.bloom_level, citations=bq.citations, rubric=bq.rubric,
                    validation={"from_bank": True}, status="ok"))
        # equivalent versions
        if variants:
            versions = sorted({v_idx for v_idx in range(max(len(v) for v in variants.values()))})
            for v_idx in versions:
                label = chr(ord("B") + v_idx)
                vpos = 0
                for sl in ordered:
                    lst = variants.get(sl, [])
                    if v_idx < len(lst):
                        vpos += 1
                        it = {**lst[v_idx], "slot": sl, "topic": items[sl].get("topic", "")}
                        db.add(_row(gen_id, it, vpos, label, sources, contexts.get(sl, [])))
                for bq in bank_rows:  # bank questions appear unchanged in every version
                    vpos += 1
                    db.add(GenerationItem(
                        generation_id=gen_id, position=vpos, version=label, group_key=f"bank-{bq.id}",
                        kind="question", item_type=bq.item_type, topic=bq.topic, question=bq.question,
                        options=bq.options, answer=bq.answer, solution=bq.solution, points=bq.points,
                        difficulty=bq.difficulty, bloom_level=bq.bloom_level, citations=bq.citations,
                        rubric=bq.rubric, validation={"from_bank": True}, status="ok"))
        report = dict(state.get("report") or {})
        report["warnings"] = list(dict.fromkeys(state.get("warnings") or []))
        report["counts"] = {
            "items": len(items),
            "flagged": sum(1 for it in items.values() if it.get("status") == "flagged"),
            "duplicates": sum(1 for it in items.values() if it.get("duplicate")),
            "sources": len(sources),
        }
        gen.report = report
        gen.blueprint = state.get("blueprint") or {}
        if state.get("title"):
            gen.title = state["title"][:300]
        gen.status = "ready"
        gen.error = None

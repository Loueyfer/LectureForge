"""Professional PDF export with Typst (full Unicode via system/Noto fonts; Markdown + LaTeX math).

Student version: questions, options, answer space, grading table. Answer key: correct options, answers,
worked solutions, rubrics and source citations. Several exam versions (A/B/C) can be exported together."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from app.core.config import get_settings
from app.models import Course, Generation, GenerationItem, User

log = logging.getLogger(__name__)
HERE = Path(__file__).parent
TEMPLATE = HERE / "templates" / "main.typ"
PACKAGES = HERE / "typst_packages"

LABELS: dict[str, dict[str, str]] = {
    "en": {"name": "Name", "student_id": "Student ID", "question_short": "Q", "points_short": "pts", "score": "Score",
           "total": "Total points", "duration": "Time", "minutes": "min", "questions": "Questions",
           "instructions": "Instructions", "answer": "Answer", "solution": "Solution", "rubric": "Grading criteria",
           "sources": "Sources", "answer_key": "ANSWER KEY", "version": "Version", "front": "Front", "back": "Back",
           "key_terms": "Key terms", "practice": "Practice questions", "page": "p."},
    "de": {"name": "Name", "student_id": "Matrikelnr.", "question_short": "Aufg.", "points_short": "P.",
           "score": "Erreicht", "total": "Gesamtpunkte", "duration": "Bearbeitungszeit", "minutes": "Min.",
           "questions": "Aufgaben", "instructions": "Hinweise", "answer": "Antwort", "solution": "Lösung",
           "rubric": "Bewertungskriterien", "sources": "Quellen", "answer_key": "LÖSUNGSSCHLÜSSEL",
           "version": "Version", "front": "Vorderseite", "back": "Rückseite", "key_terms": "Schlüsselbegriffe",
           "practice": "Übungsfragen", "page": "S."},
    "fr": {"name": "Nom", "student_id": "N° étudiant", "question_short": "Q", "points_short": "pts", "score": "Note",
           "total": "Total des points", "duration": "Durée", "minutes": "min", "questions": "Questions",
           "instructions": "Consignes", "answer": "Réponse", "solution": "Solution", "rubric": "Barème",
           "sources": "Sources", "answer_key": "CORRIGÉ", "version": "Version", "front": "Recto", "back": "Verso",
           "key_terms": "Termes clés", "practice": "Questions d'entraînement", "page": "p."},
    "es": {"name": "Nombre", "student_id": "N.º de estudiante", "question_short": "P", "points_short": "pts",
           "score": "Nota", "total": "Puntos totales", "duration": "Tiempo", "minutes": "min", "questions": "Preguntas",
           "instructions": "Instrucciones", "answer": "Respuesta", "solution": "Solución", "rubric": "Criterios",
           "sources": "Fuentes", "answer_key": "SOLUCIONARIO", "version": "Versión", "front": "Anverso",
           "back": "Reverso", "key_terms": "Términos clave", "practice": "Preguntas de práctica", "page": "p."},
}

KIND_OF = {"flashcards": "flashcards", "glossary": "glossary", "lecture_summary": "sections", "study_guide": "sections"}


def _fmt_points(p: float) -> str:
    return str(int(p)) if float(p).is_integer() else f"{p:.1f}"


def _answer_lines(item: GenerationItem) -> int:
    t = item.item_type
    if t in ("multiple_choice", "multiple_select", "true_false"):
        return 0
    if t == "fill_in_blank":
        return 2
    if t in ("short_answer", "numerical"):
        return 4
    return int(min(24, 6 + 2 * (item.points or 1)))


def _sources(citations: list[dict], page_label: str) -> str:
    seen: dict[str, list[str]] = {}
    for c in citations or []:
        title = c.get("lecture_title", "")
        ps, pe = c.get("page_start"), c.get("page_end")
        pages = f"{ps}" if ps == pe else f"{ps}–{pe}"
        seen.setdefault(title, [])
        if pages not in seen[title]:
            seen[title].append(pages)
    return "; ".join(f"{t}, {page_label} {', '.join(p)}" for t, p in seen.items())


def build_document(gen: Generation, course: Course, items: list[GenerationItem], user: User, *, variant: str,
                   versions: list[str]) -> dict[str, Any]:
    labels = LABELS.get(gen.language, LABELS["en"])
    kind = KIND_OF.get(gen.content_type, "assessment")
    if gen.content_type in ("solutions", "rubric"):
        kind = "assessment-plain"
    out_versions = []
    for v in versions:
        v_items = sorted([i for i in items if i.version == v], key=lambda i: i.position)
        rows = []
        for n, it in enumerate(v_items, 1):
            rows.append({
                "number": n, "type": it.item_type, "topic": it.topic or "", "points": float(it.points or 0),
                "points_text": _fmt_points(it.points or 0), "question": it.question or "",
                "options": [{"label": o.get("label", ""), "text": o.get("text", ""), "correct": bool(o.get("correct"))}
                            for o in (it.options or [])],
                "answer": it.answer or "", "solution": it.solution or "",
                "rubric": [{"criterion": r.get("criterion", ""), "description": r.get("description", ""),
                            "points_text": _fmt_points(float(r.get("points", 0) or 0))} for r in (it.rubric or [])]
                if (variant == "key" or gen.content_type == "rubric") else [],
                "sources": _sources(it.citations, labels["page"]),
                "lines": _answer_lines(it), "key_terms": (it.extra or {}).get("key_terms", []),
                "practice": (it.extra or {}).get("practice", []),
            })
        out_versions.append({"label": v, "items": rows})
    total = sum(r["points"] for r in out_versions[0]["items"]) if out_versions else 0
    first_items = out_versions[0]["items"] if out_versions else []
    return {
        "kind": "assessment" if kind == "assessment-plain" else kind,
        "variant": "key" if (variant == "key" or gen.content_type == "rubric") else "student",
        "lang": gen.language if len(gen.language) == 2 else "en",
        "labels": labels,
        "title": gen.title,
        "course": {"title": course.title, "code": course.code or "", "term": course.term or ""},
        "professor": user.full_name or "",
        "institution": user.institution or "",
        "instructions": (gen.blueprint or {}).get("instructions", "") if kind == "assessment" else "",
        "duration": (gen.options or {}).get("duration_minutes"),
        "total_points": total,
        "total_points_label": _fmt_points(total),
        "item_count": len(first_items) if kind.startswith("assessment") else 0,
        "version_count": len({i.version for i in items}),
        "footer": date.today().isoformat(),
        "versions": out_versions,
    }


def _runtime_root() -> Path:
    root = get_settings().storage_dir / "export_runtime"
    (root / "jobs").mkdir(parents=True, exist_ok=True)
    dst = root / "main.typ"
    if not dst.exists() or dst.read_bytes() != TEMPLATE.read_bytes():
        shutil.copyfile(TEMPLATE, dst)
    return root


def _font_paths() -> list[str]:
    paths = [p for p in os.environ.get("TYPST_FONT_PATHS", "").split(os.pathsep) if p]
    return [p for p in paths if Path(p).exists()]


def compile_pdf(doc: dict[str, Any]) -> bytes:
    import typst

    root = _runtime_root()
    job = root / "jobs" / f"{uuid.uuid4().hex}.json"
    try:
        for safe in (False, True):
            doc["safe_math"] = safe
            job.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            try:
                return typst.compile(str(root / "main.typ"), root=str(root), font_paths=_font_paths(),
                                     sys_inputs={"data": f"/jobs/{job.name}"},
                                     package_cache_path=str(PACKAGES))
            except Exception as e:  # noqa: BLE001
                if safe:
                    raise
                log.warning("Typst compile failed with math rendering (%s); retrying in safe mode", str(e)[:500])
        raise RuntimeError("unreachable")
    finally:
        job.unlink(missing_ok=True)


async def render_generation_pdf(gen: Generation, course: Course, items: list[GenerationItem], user: User, *,
                                variant: str, versions: list[str]) -> bytes:
    doc = build_document(gen, course, items, user, variant=variant, versions=versions)
    try:
        return await asyncio.to_thread(compile_pdf, doc)
    except Exception as e:  # noqa: BLE001
        log.exception("PDF export failed")
        raise HTTPException(500, f"PDF export failed: {str(e)[:300]}") from e

"""Prompt fragments shared by the agents."""

from __future__ import annotations

from app.ingestion.language import language_name

CONTENT_TYPES: dict[str, dict] = {
    "exam": {"label": "Exam", "kind": "assessment", "default_types": ["multiple_choice", "short_answer", "problem", "long_answer"],
             "desc": "a summative university exam: varied item types, clear point values, rigorous and fair"},
    "quiz": {"label": "Quiz", "kind": "assessment", "default_types": ["multiple_choice", "true_false", "short_answer"],
             "desc": "a short formative quiz: quick checks of understanding, mostly closed questions"},
    "homework": {"label": "Homework", "kind": "assessment", "default_types": ["problem", "long_answer", "proof"],
                 "desc": "a homework assignment: substantial multi-step problems that require applying the material"},
    "practice_set": {"label": "Practice problem set", "kind": "assessment",
                     "default_types": ["problem", "short_answer", "numerical"],
                     "desc": "a practice problem set for self-study with full worked solutions, graded in difficulty"},
    "exam_versions": {"label": "Equivalent exam versions", "kind": "assessment",
                      "default_types": ["multiple_choice", "short_answer", "problem"],
                      "desc": "an exam produced in several equivalent versions (A/B/C) of equal difficulty"},
    "solutions": {"label": "Solutions / answer key", "kind": "solutions", "default_types": [],
                  "desc": "complete worked solutions / an answer key for given problems"},
    "rubric": {"label": "Grading rubric", "kind": "rubric", "default_types": [],
               "desc": "analytic grading rubrics with point-weighted criteria for given problems"},
    "study_guide": {"label": "Study guide", "kind": "simple", "default_types": [],
                    "desc": "a study guide: key points, key terms and practice questions per topic"},
    "lecture_summary": {"label": "Lecture summary", "kind": "simple", "default_types": [],
                        "desc": "a structured summary of the lecture content"},
    "flashcards": {"label": "Flashcards", "kind": "simple", "default_types": [],
                   "desc": "flashcards (front: prompt/term, back: concise answer)"},
    "glossary": {"label": "Glossary", "kind": "simple", "default_types": [],
                 "desc": "a glossary of key terms with precise definitions"},
}

ITEM_TYPES: dict[str, str] = {
    "multiple_choice": "multiple choice with 4 options (A-D), exactly one correct; plausible distractors based on typical misconceptions",
    "multiple_select": "multiple select with 4-6 options, two or more correct; answer lists all correct labels",
    "true_false": "true/false statement; options 'True' and 'False' (labels A and B); justify in the solution",
    "short_answer": "short answer (1-3 sentences or a formula)",
    "long_answer": "open essay-style question requiring explanation/argumentation",
    "numerical": "calculation with a single numerical result (state units and tolerance)",
    "problem": "multi-step problem, possibly with sub-parts (a), (b), (c)",
    "proof": "proof / derivation question",
    "coding": "programming task with expected solution code",
    "fill_in_blank": "cloze sentence with ___ blanks; answer gives the missing terms",
}

BLOOM_GUIDE = (
    "Bloom's taxonomy: remember (recall facts) < understand (explain, classify) < apply (use a method on a new case) "
    "< analyze (break down, compare, diagnose) < evaluate (judge, justify) < create (design, propose, derive new). "
    "Difficulty: easy = direct recall/one step; medium = several steps or transfer; hard = non-routine, "
    "multi-concept synthesis."
)

FORMAT_RULES = (
    "Formatting: write questions and solutions in Markdown. Write ALL mathematics in LaTeX: $...$ inline and "
    "$$...$$ for display equations. For multiple-choice items put the options ONLY in the `options` array "
    "(labels A, B, C, ...), never inside the question text. Never mention source ids like [S3] in questions, "
    "options or answers (list them only in `source_ids`); solutions may refer to the lecture by name."
)


def language_rule(lang: str) -> str:
    return (f"Write everything (questions, options, answers, solutions) in {language_name(lang)}, even if the "
            "sources are in another language; keep established technical terms where appropriate.")


def format_sources(sources: list[dict], budget_chars: int) -> str:
    """Render retrieved chunks as citeable sources [S1]..."""
    out, used = [], 0
    for s in sources:
        pages = f"p. {s['page_start']}" if s["page_start"] == s["page_end"] else f"pp. {s['page_start']}-{s['page_end']}"
        head = f"[{s['sid']}] Lecture \"{s['lecture_title']}\", {pages}" + (f", section: {s['section_title']}" if s.get("section_title") else "")
        body = s["content"].strip()
        remaining = budget_chars - used - len(head) - 4
        if remaining < 200:
            break
        if len(body) > remaining:
            body = body[:remaining] + " …"
        out.append(f"{head}\n{body}")
        used += len(head) + len(body) + 4
    return "\n\n".join(out)

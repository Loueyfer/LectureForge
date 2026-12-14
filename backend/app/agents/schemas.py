"""Structured outputs exchanged with the LLM agents (validated with Pydantic, repaired on failure)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

Difficulty = Literal["easy", "medium", "hard"]
Bloom = Literal["remember", "understand", "apply", "analyze", "evaluate", "create"]
BLOOM_LEVELS: list[str] = ["remember", "understand", "apply", "analyze", "evaluate", "create"]


def _norm_bloom(v: str) -> str:
    v = (v or "").strip().lower()
    aliases = {"analyse": "analyze", "remembering": "remember", "understanding": "understand",
               "applying": "apply", "analyzing": "analyze", "analysing": "analyze", "evaluating": "evaluate",
               "creating": "create", "knowledge": "remember", "comprehension": "understand",
               "application": "apply", "analysis": "analyze", "evaluation": "evaluate", "synthesis": "create"}
    v = aliases.get(v, v)
    return v if v in BLOOM_LEVELS else "understand"


def _norm_diff(v: str) -> str:
    v = (v or "").strip().lower()
    return {"easy": "easy", "medium": "medium", "moderate": "medium", "hard": "hard", "difficult": "hard",
            "leicht": "easy", "mittel": "medium", "schwer": "hard"}.get(v, "medium")


class _Levels(BaseModel):
    @field_validator("difficulty", mode="before", check_fields=False)
    @classmethod
    def _d(cls, v):
        return _norm_diff(str(v))

    @field_validator("bloom_level", mode="before", check_fields=False)
    @classmethod
    def _b(cls, v):
        return _norm_bloom(str(v))


# ------------------------------------------------------------------------------------------ planner
class BlueprintSlot(_Levels):
    slot: int = Field(description="1-based position")
    topic: str
    focus: str = Field(default="", description="What exactly this item should assess")
    search_query: str = Field(description="Search query to find the relevant lecture passages")
    item_type: str
    difficulty: Difficulty
    bloom_level: Bloom
    points: float = 1


class Blueprint(BaseModel):
    title: str
    instructions: str = Field(default="", description="Short student-facing instructions")
    slots: list[BlueprintSlot]
    notes: str = ""


# ------------------------------------------------------------------------------------------ generator
class GenOption(BaseModel):
    label: str
    text: str
    correct: bool = False


class GenItem(_Levels):
    slot: int
    item_type: str
    topic: str = ""
    question: str
    options: list[GenOption] = Field(default_factory=list)
    answer: str = Field(description="Final answer / correct option label(s)")
    solution: str = Field(default="", description="Worked solution or explanation")
    points: float = 1
    difficulty: Difficulty = "medium"
    bloom_level: Bloom = "understand"
    source_ids: list[str] = Field(default_factory=list)


class GenBatch(BaseModel):
    items: list[GenItem]


# ------------------------------------------------------------------------------------------ solver
class SolverAnswer(BaseModel):
    slot: int
    answer: str
    selected_options: list[str] = Field(default_factory=list)
    reasoning: str = ""


class SolverBatch(BaseModel):
    solutions: list[SolverAnswer]


class Agreement(BaseModel):
    slot: int
    agrees: bool
    explanation: str = ""


class AgreementBatch(BaseModel):
    results: list[Agreement]


class FullSolution(BaseModel):
    slot: int
    answer: str
    solution: str
    source_ids: list[str] = Field(default_factory=list)


class FullSolutionBatch(BaseModel):
    solutions: list[FullSolution]


# ------------------------------------------------------------------------------------------ validator
class Verdict(BaseModel):
    slot: int
    grounded: bool = Field(description="Every fact needed is supported by the given sources")
    correct: bool = Field(description="The expected answer/solution is correct")
    clear: bool = Field(default=True, description="Unambiguous, well-posed, exactly one correct answer if MCQ")
    issues: list[str] = Field(default_factory=list)
    suggestion: str = ""


class VerdictBatch(BaseModel):
    verdicts: list[Verdict]


# ------------------------------------------------------------------------------------------ calibrator
class Calibration(_Levels):
    slot: int
    difficulty: Difficulty
    bloom_level: Bloom
    rationale: str = ""


class CalibrationBatch(BaseModel):
    items: list[Calibration]


# ------------------------------------------------------------------------------------------ rubric
class RubricCriterion(BaseModel):
    criterion: str
    points: float
    description: str = ""


class ItemRubric(BaseModel):
    slot: int
    criteria: list[RubricCriterion]


class RubricBatch(BaseModel):
    rubrics: list[ItemRubric]


# ------------------------------------------------------------------------------------------ variants
class VariantVersion(BaseModel):
    version: str
    question: str
    options: list[GenOption] = Field(default_factory=list)
    answer: str
    solution: str = ""


class ItemVariants(BaseModel):
    slot: int
    variants: list[VariantVersion]


class VariantBatch(BaseModel):
    items: list[ItemVariants]


# ------------------------------------------------------------------------------------------ duplicates
class DuplicateJudgement(BaseModel):
    same: bool = Field(description="True if both questions assess the same thing in essentially the same way")
    reason: str = ""


# ------------------------------------------------------------------------------------------ problems
class Problem(BaseModel):
    text: str
    points: float = 0


class ProblemList(BaseModel):
    problems: list[Problem]


# ------------------------------------------------------------------------------------------ simple content
class SummarySection(BaseModel):
    heading: str
    content: str = Field(description="Markdown with $LaTeX$ math")
    source_ids: list[str] = Field(default_factory=list)


class SummaryOut(BaseModel):
    sections: list[SummarySection]


class Flashcard(BaseModel):
    front: str
    back: str
    topic: str = ""
    source_ids: list[str] = Field(default_factory=list)


class FlashcardBatch(BaseModel):
    cards: list[Flashcard]


class GlossaryTerm(BaseModel):
    term: str
    definition: str
    source_ids: list[str] = Field(default_factory=list)


class GlossaryBatch(BaseModel):
    terms: list[GlossaryTerm]


class PracticeQA(BaseModel):
    question: str
    answer: str


class StudyGuideSection(BaseModel):
    topic: str
    key_points: str = Field(description="Markdown bullet list with $LaTeX$ math")
    key_terms: list[str] = Field(default_factory=list)
    practice: list[PracticeQA] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)


class StudyGuideBatch(BaseModel):
    sections: list[StudyGuideSection]

"""API request/response models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------------------------------- auth
class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)
    full_name: str = Field(default="", max_length=200)
    institution: str = Field(default="", max_length=200)
    locale: Literal["en", "de"] = "en"

    @field_validator("password")
    @classmethod
    def strong(cls, v: str) -> str:
        if v.isdigit() or v.isalpha() or len(set(v)) < 5:
            raise ValueError("Password must mix letters and digits/symbols")
        return v


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class UserOut(ORM):
    id: uuid.UUID
    email: str
    full_name: str
    institution: str
    locale: str
    created_at: datetime


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    institution: str | None = Field(default=None, max_length=200)
    locale: Literal["en", "de"] | None = None


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# ------------------------------------------------------------------------------------------- courses
class CourseIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    code: str = Field(default="", max_length=50)
    term: str = Field(default="", max_length=50)
    description: str = Field(default="", max_length=5000)
    language: str = Field(default="en", min_length=2, max_length=10)


class CourseUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    code: str | None = Field(default=None, max_length=50)
    term: str | None = Field(default=None, max_length=50)
    description: str | None = Field(default=None, max_length=5000)
    language: str | None = Field(default=None, min_length=2, max_length=10)


class CourseOut(ORM):
    id: uuid.UUID
    title: str
    code: str
    term: str
    description: str
    language: str
    created_at: datetime
    updated_at: datetime
    lecture_count: int = 0
    generation_count: int = 0


# ------------------------------------------------------------------------------------------- lectures
class LectureOut(ORM):
    id: uuid.UUID
    course_id: uuid.UUID
    title: str
    filename: str
    file_size: int
    page_count: int
    language: str | None
    language_confidence: float | None
    status: str
    error: str | None
    position: int
    meta: dict[str, Any]
    job_id: uuid.UUID | None
    created_at: datetime


class LectureUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    position: int | None = None
    language: str | None = Field(default=None, min_length=2, max_length=10)


class UploadResult(BaseModel):
    lecture: LectureOut
    duplicate: bool = False


class TopicOut(ORM):
    id: uuid.UUID
    lecture_id: uuid.UUID
    name: str
    summary: str
    page_start: int
    page_end: int


class PageOut(ORM):
    page_number: int
    text: str
    source: str


# ------------------------------------------------------------------------------------------- jobs
class JobOut(ORM):
    id: uuid.UUID
    kind: str
    status: str
    progress: float
    stage: str
    message: str
    steps: list[dict[str, Any]]
    result: dict[str, Any]
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


# ------------------------------------------------------------------------------------------- generation
ContentType = Literal[
    "exam", "quiz", "homework", "practice_set", "exam_versions", "solutions", "rubric",
    "study_guide", "lecture_summary", "flashcards", "glossary",
]
ItemType = Literal[
    "multiple_choice", "multiple_select", "true_false", "short_answer", "long_answer", "numerical",
    "problem", "proof", "coding", "fill_in_blank",
]


class DifficultyMix(BaseModel):
    easy: int = Field(default=30, ge=0, le=100)
    medium: int = Field(default=50, ge=0, le=100)
    hard: int = Field(default=20, ge=0, le=100)


class GenerationOptions(BaseModel):
    num_items: int = Field(default=10, ge=1, le=60)
    item_types: list[ItemType] = Field(default_factory=list)
    difficulty: DifficultyMix = Field(default_factory=DifficultyMix)
    total_points: int | None = Field(default=None, ge=1, le=1000)
    num_versions: int = Field(default=2, ge=2, le=5)
    include_bank_question_ids: list[uuid.UUID] = Field(default_factory=list)
    duration_minutes: int | None = Field(default=None, ge=5, le=600)
    source_generation_id: uuid.UUID | None = None  # for solutions / rubric from an existing set


class GenerationIn(BaseModel):
    course_id: uuid.UUID
    lecture_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    content_type: ContentType
    title: str | None = Field(default=None, max_length=300)
    language: str | None = Field(default=None, min_length=2, max_length=10)
    prompt: str = Field(default="", max_length=8000)
    options: GenerationOptions = Field(default_factory=GenerationOptions)


class ItemOut(ORM):
    id: uuid.UUID
    generation_id: uuid.UUID
    position: int
    version: str
    group_key: str
    kind: str
    item_type: str
    topic: str
    question: str
    options: list[dict[str, Any]]
    answer: str
    solution: str
    points: float
    difficulty: str
    bloom_level: str
    citations: list[dict[str, Any]]
    validation: dict[str, Any]
    rubric: list[dict[str, Any]]
    duplicate: dict[str, Any]
    status: str
    extra: dict[str, Any]
    history_count: int = 0
    updated_at: datetime


class ItemUpdate(BaseModel):
    question: str | None = Field(default=None, max_length=50000)
    options: list[dict[str, Any]] | None = None
    answer: str | None = Field(default=None, max_length=50000)
    solution: str | None = Field(default=None, max_length=100000)
    points: float | None = Field(default=None, ge=0, le=1000)
    difficulty: Literal["easy", "medium", "hard"] | None = None
    bloom_level: str | None = Field(default=None, max_length=20)
    topic: str | None = Field(default=None, max_length=300)
    rubric: list[dict[str, Any]] | None = None
    status: Literal["ok", "flagged"] | None = None


class ItemCreate(BaseModel):
    bank_question_id: uuid.UUID | None = None
    kind: str = "question"
    item_type: ItemType = "short_answer"
    question: str = ""
    answer: str = ""
    solution: str = ""
    points: float = 1
    version: str = "A"


class ReorderIn(BaseModel):
    item_ids: list[uuid.UUID]


class RegenerateIn(BaseModel):
    instruction: str = Field(default="", max_length=2000)


class GenerationOut(ORM):
    id: uuid.UUID
    course_id: uuid.UUID
    content_type: str
    title: str
    language: str
    prompt: str
    lecture_ids: list[uuid.UUID]
    options: dict[str, Any]
    status: str
    job_id: uuid.UUID | None
    blueprint: dict[str, Any]
    report: dict[str, Any]
    error: str | None
    created_at: datetime
    updated_at: datetime
    item_count: int = 0


class GenerationDetail(GenerationOut):
    items: list[ItemOut] = []
    job: JobOut | None = None


class GenerationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)


# ------------------------------------------------------------------------------------------- bank
class BankQuestionOut(ORM):
    id: uuid.UUID
    course_id: uuid.UUID | None
    item_type: str
    topic: str
    question: str
    options: list[dict[str, Any]]
    answer: str
    solution: str
    points: float
    difficulty: str
    bloom_level: str
    language: str
    tags: list[str]
    citations: list[dict[str, Any]]
    rubric: list[dict[str, Any]]
    times_used: int
    created_at: datetime


class BankSaveIn(BaseModel):
    item_id: uuid.UUID
    tags: list[str] = Field(default_factory=list, max_length=20)


class BankUpdate(BaseModel):
    question: str | None = Field(default=None, max_length=50000)
    answer: str | None = Field(default=None, max_length=50000)
    solution: str | None = Field(default=None, max_length=100000)
    tags: list[str] | None = Field(default=None, max_length=20)
    difficulty: Literal["easy", "medium", "hard"] | None = None
    topic: str | None = Field(default=None, max_length=300)
    points: float | None = Field(default=None, ge=0, le=1000)


class Page(BaseModel):
    items: list[Any]
    total: int

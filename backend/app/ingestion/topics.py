"""Extract the main topics of a lecture (with page ranges) for planning and the coverage map."""

from __future__ import annotations

import logging

from pydantic import BaseModel, Field

from app.ingestion.chunker import ChunkDraft
from app.ingestion.language import language_name
from app.llm.base import LLMError, Message
from app.llm.router import LLMRouter

log = logging.getLogger(__name__)


class TopicOut(BaseModel):
    name: str = Field(description="Short topic name (3-8 words)")
    summary: str = Field(description="One sentence describing what the lecture says about it")
    page_start: int
    page_end: int


class TopicsOut(BaseModel):
    topics: list[TopicOut]


def _outline(chunks: list[ChunkDraft], budget: int = 14000) -> str:
    lines: list[str] = []
    per = max(120, budget // max(1, len(chunks)))
    for c in chunks:
        snippet = " ".join(c.content.split())[:per]
        lines.append(f"[p.{c.page_start}-{c.page_end}] {c.section_title or '(untitled)'} :: {snippet}")
    return "\n".join(lines)[:budget]


async def extract_topics(router: LLMRouter, title: str, chunks: list[ChunkDraft], language: str,
                         page_count: int) -> list[TopicOut]:
    if not chunks:
        return []
    msgs = [
        Message("system", "You analyse university lecture material and list its main teachable topics."),
        Message(
            "user",
            f"Lecture: {title} ({page_count} pages, language: {language_name(language)}).\n"
            "Outline (page range, section, excerpt):\n"
            f"{_outline(chunks)}\n\n"
            "List the 4-15 main topics a student must learn from this lecture, in lecture order. Topic names "
            f"and summaries in {language_name(language)}. Page ranges must be within 1-{page_count}. "
            "Skip administrative content (organisation, literature lists, exam dates).",
        ),
    ]
    try:
        out = await router.structured("topics", msgs, TopicsOut)
        topics = [t for t in out.topics if t.name.strip()]
        for t in topics:
            t.page_start = min(max(1, t.page_start), page_count)
            t.page_end = min(max(t.page_start, t.page_end), page_count)
        if topics:
            return topics[:20]
    except LLMError as e:
        log.warning("topic extraction via LLM failed (%s); using section headings", e)
    return headings_as_topics(chunks)


def headings_as_topics(chunks: list[ChunkDraft]) -> list[TopicOut]:
    seen: dict[str, TopicOut] = {}
    for c in chunks:
        name = (c.heading_path[-1] if c.heading_path else c.section_title.split(" / ")[0]).strip()
        if not name:
            continue
        if name in seen:
            seen[name].page_end = max(seen[name].page_end, c.page_end)
        else:
            seen[name] = TopicOut(name=name[:200], summary=" ".join(c.content.split())[:200],
                                  page_start=c.page_start, page_end=c.page_end)
    return list(seen.values())[:20]

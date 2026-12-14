"""Section-aware chunking. Chunks follow headings, keep page ranges and section titles, merge tiny
sections (one slide = one heading) and split oversized ones at paragraph/sentence boundaries."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.llm.config import IngestionConfig


@dataclass
class PageBlock:
    kind: str
    text: str
    page: int
    level: int = 0


@dataclass
class ChunkDraft:
    content: str
    page_start: int
    page_end: int
    section_title: str
    heading_path: list[str] = field(default_factory=list)

    def embed_text(self, lecture_title: str) -> str:
        path = " > ".join([lecture_title, *self.heading_path]) if self.heading_path else lecture_title
        return f"{path}\n{self.content}"


_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ0-9\-\[$(])")


def _split_long(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    parts: list[str] = []
    buf = ""
    for piece in re.split(r"\n{2,}", text):
        sentences = _SENT.split(piece) if len(piece) > max_chars else [piece]
        for s in sentences:
            while len(s) > max_chars:  # pathological: no sentence boundaries
                parts.append((buf + " " + s[:max_chars]).strip())
                buf, s = "", s[max_chars:]
            if len(buf) + len(s) + 1 > max_chars and buf:
                parts.append(buf.strip())
                buf = ""
            buf += ("\n\n" if buf and s is sentences[0] else " ") + s if buf else s
    if buf.strip():
        parts.append(buf.strip())
    return parts


def chunk_blocks(blocks: list[PageBlock], cfg: IngestionConfig) -> list[ChunkDraft]:
    target, max_chars, overlap = cfg.chunk_target_chars, cfg.chunk_max_chars, cfg.chunk_overlap_chars
    min_section = target // 3  # smaller sections (e.g. a near-empty slide) are merged with the next one
    chunks: list[ChunkDraft] = []
    stack: list[tuple[int, str]] = []  # (level, title)

    cur_lines: list[str] = []
    cur_pages: list[int] = []
    cur_path: list[str] = []
    cur_titles: list[str] = []
    has_new = False  # true once real (non-overlap, non-heading) text was added since the last flush

    def size() -> int:
        return sum(len(x) + 1 for x in cur_lines)

    def flush(carry_overlap: bool = False) -> None:
        nonlocal cur_lines, cur_pages, cur_titles, has_new, cur_path
        text = "\n".join(cur_lines).strip()
        if text and has_new:
            title = " / ".join(dict.fromkeys(t for t in cur_titles if t))[:480]
            for piece in _split_long(text, max_chars):
                chunks.append(ChunkDraft(piece, min(cur_pages), max(cur_pages), title, list(cur_path)))
        tail = text[-overlap:] if carry_overlap and overlap and text else ""
        cur_lines = [tail] if tail else []
        cur_pages = cur_pages[-1:] if tail else []
        cur_titles = cur_titles[-1:] if tail else []
        cur_path = [t for _, t in stack]
        has_new = False

    for b in blocks:
        text = b.text.strip()
        if not text:
            continue
        if b.kind == "heading":
            level = max(1, b.level)
            # a new section starts: flush unless the current one is still tiny (merge slides)
            if size() >= min_section:
                flush()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, text))
            if not cur_lines:
                cur_path = [t for _, t in stack]
            cur_titles.append(text)
            cur_lines.append(f"{'#' * min(level, 4)} {text}")
            cur_pages.append(b.page)
            continue
        if not cur_lines:
            cur_path = [t for _, t in stack]
        cur_lines.append(text)
        cur_pages.append(b.page)
        has_new = True
        if size() >= target:
            flush(carry_overlap=True)
    flush()
    return chunks

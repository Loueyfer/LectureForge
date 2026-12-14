"""Vision step: only scanned / low-text pages, figures and formulas are sent to the vision model
(local Qwen-VL by default, Gemini as fallback for pages it cannot read). Results are cached by image hash."""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.language import language_name
from app.ingestion.parser import Block, ParsedDocument, crop_region_png, render_page_png
from app.llm.base import ImageInput, LLMError, Message
from app.llm.config import IngestionConfig
from app.llm.router import LLMRouter
from app.models import VisionCache

log = logging.getLogger(__name__)

VisionTaskKind = Literal["page", "figure", "formula"]


@dataclass
class VisionTask:
    kind: VisionTaskKind
    page: int
    block_index: int | None = None  # figure/formula block to fill; None for whole pages


PROMPTS = {
    "page": (
        "You are digitising a page of university lecture material (slide, handout or scanned page).\n"
        "Transcribe ALL content faithfully in its original language ({lang} expected). Keep the structure: "
        "use '#'/'##' for titles, '-' for bullet points, Markdown tables for tables. Write every mathematical "
        "expression in LaTeX ($...$ inline, $$...$$ display). For diagrams, charts or images write "
        "[Figure: <precise description incl. labels, axes, values and the key takeaway>]. "
        "Output only the transcription, no preamble."
    ),
    "figure": (
        "This image is a figure from a university lecture. Describe it for a student who cannot see it, in "
        "{lang}: type (diagram / chart / plot / table / photo), all labels and axis titles, important values, "
        "relations or trends, and the main takeaway. Transcribe equations in LaTeX ($...$). Be precise and "
        "concise (max ~150 words). Output only the description."
    ),
    "formula": (
        "Convert the mathematical content in this image to LaTeX. Output ONLY the LaTeX code without $ "
        "delimiters or explanations. If the image contains no mathematics, output NONE."
    ),
}

_REFUSAL = re.compile(r"\b(I('m| am) (unable|not able)|cannot (see|read|view)|can't (see|read)|no image|"
                      r"unable to (see|read|view)|ich kann (das|die|kein))", re.I)


def acceptable(kind: VisionTaskKind, text: str) -> bool:
    t = text.strip()
    if not t or _REFUSAL.search(t[:300]):
        return False
    if kind == "page" and len(t) < 15:
        return False
    words = t.split()
    if len(words) > 30 and len(set(words)) / len(words) < 0.12:  # degenerate repetition
        return False
    return True


def plan_vision_tasks(doc: ParsedDocument, cfg: IngestionConfig, pdf_path: Path) -> list[VisionTask]:
    chars = doc.page_chars()
    pages_with_images = {b.page for b in doc.blocks if b.kind == "figure"}
    # a page goes to the vision model when its text layer is (nearly) empty — a scan — or when it has little
    # text plus an image (diagram slides). Short title slides without images are left alone.
    low_pages = {p for p, c in chars.items()
                 if c < cfg.low_text_threshold_chars and (c < 25 or p in pages_with_images)}
    tasks: list[VisionTask] = [VisionTask("page", p) for p in sorted(low_pages)]
    formulas, figures = [], []
    for idx, b in enumerate(doc.blocks):
        if b.page in low_pages or b.bbox is None:
            continue
        if b.kind == "formula" and _looks_garbled_formula(b.text):
            formulas.append(VisionTask("formula", b.page, idx))
        elif b.kind == "figure":
            l, t, r, bt = b.bbox
            # bbox in points; figure size in px at 2x scale
            if min(r - l, bt - t) * 2 >= cfg.min_figure_px:
                figures.append(VisionTask("figure", b.page, idx))
    tasks.extend(formulas)
    tasks.extend(figures)
    if len(tasks) > cfg.max_vision_calls:
        log.info("capping vision tasks %d -> %d", len(tasks), cfg.max_vision_calls)
        tasks = tasks[: cfg.max_vision_calls]
    return tasks


def _looks_garbled_formula(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    # text-layer formulas usually lose structure (sub/superscripts, fractions); LaTeX is better for RAG
    return not t.startswith("$") and bool(re.search(r"[∑∫∏√≤≥≠≈∞∂∇αβγδεθλμσφω^_=]", t))


async def run_vision(
    db: AsyncSession,
    router: LLMRouter,
    doc: ParsedDocument,
    pdf_path: Path,
    tasks: list[VisionTask],
    *,
    language: str | None,
    cfg: IngestionConfig,
    on_progress: Callable[[int, int], Awaitable[None]] | None = None,
) -> dict[int, str]:
    """Execute vision tasks. Mutates figure/formula blocks in `doc`; returns {page: transcription} for pages."""
    page_texts: dict[int, str] = {}
    primary_model = router.chain("vision")[0][1].model
    lang = language_name(language) if language else "the document's language"
    for n, task in enumerate(tasks, 1):
        if on_progress:
            await on_progress(n, len(tasks))
        try:
            if task.kind == "page":
                png = render_page_png(pdf_path, task.page, cfg.page_image_scale)
            else:
                block = doc.blocks[task.block_index]  # type: ignore[index]
                png, _ = crop_region_png(pdf_path, task.page, block.bbox)  # type: ignore[arg-type]
        except Exception as e:  # noqa: BLE001
            log.warning("could not render %s on page %d: %s", task.kind, task.page, e)
            continue

        img_hash = hashlib.sha256(png).hexdigest()
        cached = await db.scalar(
            select(VisionCache.text).where(VisionCache.image_hash == img_hash, VisionCache.task == task.kind,
                                           VisionCache.model == primary_model)
        )
        if cached is None:
            prompt = PROMPTS[task.kind].format(lang=lang)
            try:
                resp = await router.text(
                    "vision",
                    [Message("user", prompt, [ImageInput(png, "image/png")])],
                    accept=lambda t, k=task.kind: acceptable(k, t),
                )
                cached = resp.text.strip()
            except LLMError as e:
                log.warning("vision failed for %s p.%d: %s", task.kind, task.page, e)
                continue
            db.add(VisionCache(image_hash=img_hash, task=task.kind, model=primary_model, text=cached))
            await db.flush()

        if task.kind == "page":
            page_texts[task.page] = cached
        elif task.kind == "formula":
            if cached.strip().upper() != "NONE":
                latex = cached.strip().strip("$").strip()
                doc.blocks[task.block_index].text = f"$$ {latex} $$"  # type: ignore[index]
        else:
            b: Block = doc.blocks[task.block_index]  # type: ignore[index]
            caption = f" ({b.text})" if b.text else ""
            b.text = f"[Figure{caption}: {cached}]"
    return page_texts

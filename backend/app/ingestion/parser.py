"""PDF parsing into an ordered list of layout blocks.

Primary: Docling (layout analysis, reading order, headings, tables -> Markdown). OCR is disabled on purpose:
scanned / low-text pages, figures and formulas are routed to the vision model instead (see vision.py).
Fallback: pypdfium2 text extraction with slide-title heuristics (fast; used in tests and if Docling fails).
Page renders and crops always come from pypdfium2, so Docling never has to keep page images in memory.
"""

from __future__ import annotations

import io
import logging
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from app.llm.config import IngestionConfig

log = logging.getLogger(__name__)

BlockKind = Literal["heading", "text", "list", "table", "figure", "formula", "code", "caption"]


@dataclass
class Block:
    kind: BlockKind
    text: str
    page: int
    level: int = 0
    bbox: tuple[float, float, float, float] | None = None  # l, t, r, b in PDF points, top-left origin

    def to_dict(self) -> dict:
        return {"kind": self.kind, "text": self.text, "page": self.page, "level": self.level}


@dataclass
class ParsedDocument:
    page_count: int
    blocks: list[Block]
    parser: str
    title: str | None = None
    page_sizes: dict[int, tuple[float, float]] = field(default_factory=dict)

    def page_chars(self) -> dict[int, int]:
        counts = {p: 0 for p in range(1, self.page_count + 1)}
        for b in self.blocks:
            if b.kind not in ("figure",):
                counts[b.page] = counts.get(b.page, 0) + len(b.text.strip())
        return counts


# ------------------------------------------------------------------------------------------ rendering
def render_page_png(pdf_path: Path, page: int, scale: float = 1.6) -> bytes:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        img = pdf[page - 1].render(scale=scale).to_pil()
        return _png(img)
    finally:
        pdf.close()


def crop_region_png(pdf_path: Path, page: int, bbox: tuple[float, float, float, float], scale: float = 2.0,
                    pad: float = 4.0) -> tuple[bytes, tuple[int, int]]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        p = pdf[page - 1]
        w, h = p.get_size()
        img = p.render(scale=scale).to_pil()
        l, t, r, b = bbox
        box = (max(0, (l - pad) * scale), max(0, (t - pad) * scale), min(w * scale, (r + pad) * scale),
               min(h * scale, (b + pad) * scale))
        if box[2] - box[0] < 4 or box[3] - box[1] < 4:
            raise ValueError("empty crop")
        crop = img.crop(tuple(int(x) for x in box))
        return _png(crop), crop.size
    finally:
        pdf.close()


def _png(img) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def pdf_page_count(pdf_path: Path) -> int:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        return len(pdf)
    finally:
        pdf.close()


# ------------------------------------------------------------------------------------------ docling
_converter = None
_converter_lock = threading.Lock()


def _docling_converter():
    global _converter
    with _converter_lock:
        if _converter is None:
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions
            from docling.document_converter import DocumentConverter, PdfFormatOption

            opts = PdfPipelineOptions()
            opts.do_ocr = False  # scanned pages go to Qwen-VL
            opts.do_table_structure = True
            opts.generate_page_images = False
            opts.generate_picture_images = False
            _converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
        return _converter


def parse_with_docling(pdf_path: Path) -> ParsedDocument:
    from docling_core.types.doc import DocItemLabel, SectionHeaderItem, TableItem

    conv = _docling_converter()
    with _converter_lock:  # converter is not guaranteed thread-safe
        result = conv.convert(str(pdf_path))
    doc = result.document
    page_sizes = {int(no): (float(p.size.width), float(p.size.height)) for no, p in doc.pages.items()}
    page_count = max(page_sizes) if page_sizes else pdf_page_count(pdf_path)
    blocks: list[Block] = []
    title: str | None = None
    skip = {DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER}
    picture_labels = {DocItemLabel.PICTURE} | ({DocItemLabel.CHART} if hasattr(DocItemLabel, "CHART") else set())

    for item, _level in doc.iterate_items():
        label = getattr(item, "label", None)
        if label in skip or not getattr(item, "prov", None):
            continue
        prov = item.prov[0]
        page = int(prov.page_no)
        bbox = None
        try:
            ph = page_sizes.get(page, (0, 0))[1]
            bb = prov.bbox.to_top_left_origin(page_height=ph)
            bbox = (float(bb.l), float(bb.t), float(bb.r), float(bb.b))
        except Exception:  # noqa: BLE001
            pass
        text = (getattr(item, "text", "") or "").strip()

        if label == DocItemLabel.TITLE:
            title = title or text
            blocks.append(Block("heading", text, page, 1, bbox))
        elif isinstance(item, SectionHeaderItem) or label == DocItemLabel.SECTION_HEADER:
            blocks.append(Block("heading", text, page, int(getattr(item, "level", 1) or 1) + 1, bbox))
        elif isinstance(item, TableItem) or label == DocItemLabel.TABLE:
            try:
                md = item.export_to_markdown(doc=doc)
            except Exception:  # noqa: BLE001
                md = text
            if md.strip():
                blocks.append(Block("table", md.strip(), page, 0, bbox))
        elif label in picture_labels:
            cap = ""
            try:
                cap = item.caption_text(doc) or ""
            except Exception:  # noqa: BLE001
                pass
            blocks.append(Block("figure", cap.strip(), page, 0, bbox))
        elif label == DocItemLabel.FORMULA:
            blocks.append(Block("formula", text, page, 0, bbox))
        elif label == DocItemLabel.LIST_ITEM:
            if text:
                blocks.append(Block("list", f"- {text}", page, 0, bbox))
        elif label == DocItemLabel.CODE:
            if text:
                blocks.append(Block("code", f"```\n{text}\n```", page, 0, bbox))
        elif label == DocItemLabel.CAPTION:
            if text:
                blocks.append(Block("caption", text, page, 0, bbox))
        elif text:
            blocks.append(Block("text", text, page, 0, bbox))

    return ParsedDocument(page_count=page_count, blocks=blocks, parser="docling", title=title,
                          page_sizes=page_sizes)


# ------------------------------------------------------------------------------------------ pypdfium2
_NUMBERED = re.compile(r"^(\d+(\.\d+)*\.?|[IVX]+\.|Chapter|Kapitel|Section|Abschnitt)\s+\S", re.I)


def parse_with_pypdfium(pdf_path: Path, min_figure_pt: float = 60) -> ParsedDocument:
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    pdf = pdfium.PdfDocument(str(pdf_path))
    blocks: list[Block] = []
    sizes: dict[int, tuple[float, float]] = {}
    try:
        for i in range(len(pdf)):
            page = pdf[i]
            pno = i + 1
            w, h = page.get_size()
            sizes[pno] = (w, h)
            raw = page.get_textpage().get_text_range() or ""
            lines = [ln.strip() for ln in raw.replace("\r", "").split("\n")]
            paras: list[str] = []
            cur: list[str] = []
            # slide/page title: a short first line without final punctuation becomes its own paragraph
            first = next((i for i, ln in enumerate(lines) if ln), None)
            if first is not None and len(lines[first]) <= 90 and not lines[first].endswith((".", ",", ";", ":")):
                paras.append(lines[first])
                lines = lines[first + 1 :]
            for ln in lines:
                if not ln:
                    if cur:
                        paras.append(" ".join(cur))
                        cur = []
                    continue
                if ln.startswith(("•", "-", "–", "▪", "◦", "*")) and cur:
                    paras.append(" ".join(cur))
                    cur = []
                cur.append(ln)
            if cur:
                paras.append(" ".join(cur))
            for j, para in enumerate(paras):
                is_heading = (j == 0 and len(para) <= 90 and not para.endswith((".", ":", ";", ","))) or (
                    len(para) <= 80 and bool(_NUMBERED.match(para))
                )
                if is_heading:
                    blocks.append(Block("heading", para, pno, 2))
                elif para.startswith(("•", "-", "–", "▪", "◦", "*")):
                    blocks.append(Block("list", "- " + para.lstrip("•-–▪◦* ").strip(), pno))
                else:
                    blocks.append(Block("text", para, pno))
            # image objects -> figure blocks (so the vision model can describe them)
            try:
                for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=2):
                    left, bottom, right, top = obj.get_pos()
                    if (right - left) >= min_figure_pt and (top - bottom) >= min_figure_pt:
                        blocks.append(Block("figure", "", pno, 0, (left, h - top, right, h - bottom)))
            except Exception:  # noqa: BLE001
                pass
    finally:
        pdf.close()
    title = next((b.text for b in blocks if b.kind == "heading"), None)
    return ParsedDocument(page_count=len(sizes), blocks=blocks, parser="pypdfium2", title=title, page_sizes=sizes)


def parse_pdf(pdf_path: Path, cfg: IngestionConfig) -> ParsedDocument:
    if cfg.parser == "docling":
        try:
            return parse_with_docling(pdf_path)
        except Exception as e:  # noqa: BLE001
            log.exception("Docling failed on %s, falling back to pypdfium2: %s", pdf_path.name, e)
    return parse_with_pypdfium(pdf_path)

"""Ingestion job: parse -> vision (only where needed) -> language -> chunk -> embed -> topics.

Caching: identical files (same SHA-256 + pipeline version) are never parsed twice: pages are copied from
the earlier result; embeddings are re-used from embedding_cache; vision outputs from vision_cache.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path

from sqlalchemy import delete, select, text, update

from app.db.session import session_scope
from app.embeddings.base import get_embedder, to_pgvector
from app.embeddings.store import embed_texts_cached, ensure_vector_index
from app.ingestion.chunker import ChunkDraft, PageBlock, chunk_blocks
from app.ingestion.language import detect_document_language, detect_language, fts_config_for
from app.ingestion.parser import ParsedDocument, parse_pdf
from app.ingestion.topics import extract_topics
from app.ingestion.vision import plan_vision_tasks, run_vision
from app.llm.config import get_models_config
from app.llm.ollama import OllamaClient
from app.llm.router import get_router
from app.models import BankQuestion, Chunk, ChunkEmbedding, Lecture, LecturePage, LectureTopic
from app.services.jobs import JobContext, job_handler

log = logging.getLogger(__name__)
PIPELINE_VERSION = "1.1"


def _vision_text_to_blocks(text_: str, page: int) -> list[dict]:
    blocks: list[dict] = []
    para: list[str] = []

    def flush():
        if para:
            blocks.append({"kind": "text", "text": "\n".join(para).strip(), "page": page, "level": 0})
            para.clear()

    for line in text_.splitlines():
        s = line.strip()
        if not s:
            flush()
        elif s.startswith("#"):
            flush()
            level = len(s) - len(s.lstrip("#"))
            blocks.append({"kind": "heading", "text": s.lstrip("#").strip(), "page": page, "level": level + 1})
        else:
            para.append(s)
    flush()
    return blocks


def _pages_from_parsed(doc: ParsedDocument, vision_pages: dict[int, str]) -> list[dict]:
    pages: list[dict] = []
    for p in range(1, doc.page_count + 1):
        if p in vision_pages:
            blocks = _vision_text_to_blocks(vision_pages[p], p)
            source = "vision"
        else:
            blocks = [b.to_dict() for b in doc.blocks if b.page == p and b.text.strip()]
            source = "parser"
        page_text = "\n\n".join(
            (("#" * min(b["level"], 4) + " ") if b["kind"] == "heading" else "") + b["text"] for b in blocks
        )
        pages.append({"page_number": p, "text": page_text, "source": source, "blocks": blocks})
    return pages


async def _ingest_failed(ctx: JobContext, msg: str) -> None:
    async with session_scope() as db:
        await db.execute(update(Lecture).where(Lecture.id == uuid.UUID(ctx.payload["lecture_id"]))
                         .values(status="failed", error=msg[:2000]))


@job_handler("ingest", on_failure=_ingest_failed)
async def ingest_job(ctx: JobContext) -> dict:
    lecture_id = uuid.UUID(ctx.payload["lecture_id"])
    mc = get_models_config()
    router = get_router()
    embedder = get_embedder()
    ctx.define_steps([
        ("parse", "Parsing PDF (text, tables, layout)"),
        ("vision", "Reading figures, formulas & scanned pages"),
        ("language", "Detecting language"),
        ("chunk", "Chunking by section"),
        ("embed", "Embedding"),
        ("topics", "Extracting topics"),
    ])

    async with session_scope() as db:
        lec = await db.get(Lecture, lecture_id)
        if lec is None:
            raise RuntimeError("lecture disappeared")
        lec.status, lec.error = "processing", None
        pdf_path, sha, title = Path(lec.file_path), lec.file_sha256, lec.title
        owner_id, course_id = lec.owner_id, lec.course_id
        donor_id = await db.scalar(
            select(Lecture.id).where(Lecture.file_sha256 == sha, Lecture.status == "ready",
                                     Lecture.pipeline_version == PIPELINE_VERSION, Lecture.id != lecture_id).limit(1)
        )
        donor_pages = []
        donor_meta: dict = {}
        if donor_id:
            donor_meta = dict((await db.get(Lecture, donor_id)).meta or {})
            donor_pages = [
                {"page_number": p.page_number, "text": p.text, "source": p.source, "blocks": p.meta.get("blocks", [])}
                for p in (await db.scalars(select(LecturePage).where(LecturePage.lecture_id == donor_id)
                                           .order_by(LecturePage.page_number))).all()
            ]

    vision_count = 0
    parser_name = "cache"
    if donor_pages:
        pages = donor_pages
        vision_count = int(donor_meta.get("vision_regions", 0))
        await ctx.step("parse", "done", "Re-used cached parse of an identical file", progress=0.3)
        await ctx.step("vision", "skipped", "cached")
    else:
        await ctx.step("parse", "running", "Analysing layout…", progress=0.03)
        parsed = await asyncio.to_thread(parse_pdf, pdf_path, mc.ingestion)
        parser_name = parsed.parser
        await ctx.step("parse", "done", f"{parsed.page_count} pages, {len(parsed.blocks)} blocks ({parsed.parser})",
                       progress=0.25)
        prelim_lang, _ = detect_language(" ".join(b.text for b in parsed.blocks[:400]))
        tasks = plan_vision_tasks(parsed, mc.ingestion, pdf_path)
        vision_count = len(tasks)
        if tasks:
            await ctx.step("vision", "running", f"0/{len(tasks)}", progress=0.27)

            async def on_progress(i: int, n: int) -> None:
                await ctx.update(progress=0.27 + 0.38 * (i - 1) / max(1, n), message=f"Vision {i}/{n}")
                for s in ctx.steps:
                    if s["key"] == "vision":
                        s["detail"] = f"{i}/{n}"

            async with session_scope() as db:
                vision_pages = await run_vision(db, router, parsed, pdf_path, tasks, language=prelim_lang,
                                                cfg=mc.ingestion, on_progress=on_progress)
            await ctx.step("vision", "done", f"{len(tasks)} region(s) read", progress=0.65)
            await _unload_vision_model(router)
        else:
            vision_pages = {}
            await ctx.step("vision", "skipped", "No scanned pages or figures", progress=0.65)
        pages = _pages_from_parsed(parsed, vision_pages)

    # ---- language
    await ctx.step("language", "running", progress=0.67)
    lang, conf = detect_document_language([p["text"] for p in pages])
    await ctx.step("language", "done", f"{lang} ({conf:.0%})", progress=0.7)

    # ---- chunk
    await ctx.step("chunk", "running", progress=0.71)
    blocks = [PageBlock(b["kind"], b["text"], int(b.get("page", p["page_number"])), int(b.get("level", 0)))
              for p in pages for b in p["blocks"]]
    drafts = chunk_blocks(blocks, mc.ingestion)
    chunk_langs = []
    for d in drafts:
        cl, cc = detect_language(d.content) if len(d.content) > 250 else (lang, 0.0)
        chunk_langs.append(cl if cc >= 0.6 else lang)
    await ctx.step("chunk", "done", f"{len(drafts)} chunks", progress=0.74)

    async with session_scope() as db:
        await db.execute(delete(LectureTopic).where(LectureTopic.lecture_id == lecture_id))
        await db.execute(delete(Chunk).where(Chunk.lecture_id == lecture_id))
        await db.execute(delete(LecturePage).where(LecturePage.lecture_id == lecture_id))
        for p in pages:
            db.add(LecturePage(lecture_id=lecture_id, page_number=p["page_number"], text=p["text"],
                               source=p["source"], meta={"blocks": p["blocks"]}))
        chunk_rows: list[Chunk] = []
        for i, (d, cl) in enumerate(zip(drafts, chunk_langs, strict=True)):
            row = Chunk(id=uuid.uuid4(), owner_id=owner_id, course_id=course_id, lecture_id=lecture_id, ordinal=i,
                        page_start=d.page_start, page_end=d.page_end, section_title=d.section_title[:500],
                        heading_path=d.heading_path, content=d.content,
                        content_hash=_hash(d.embed_text(title)), language=cl, fts_config=fts_config_for(cl))
            chunk_rows.append(row)
            db.add(row)
        await db.flush()
        await db.execute(text(
            "UPDATE chunks SET tsv = setweight(to_tsvector(fts_config::regconfig, coalesce(section_title, '')), 'A') "
            "|| setweight(to_tsvector(fts_config::regconfig, content), 'B') WHERE lecture_id = :lid"
        ), {"lid": lecture_id})

        # ---- embed
        await ctx.step("embed", "running", f"0/{len(drafts)}", progress=0.76)
        embed_texts = [d.embed_text(title) for d in drafts]
        vectors: list[list[float]] = []
        batch = 32
        for i in range(0, len(embed_texts), batch):
            vectors.extend(await embed_texts_cached(db, embedder, embed_texts[i : i + batch]))
            await ctx.update(progress=0.76 + 0.14 * min(1, (i + batch) / max(1, len(embed_texts))),
                             message=f"Embedded {min(i + batch, len(embed_texts))}/{len(embed_texts)}")
        await _insert_chunk_embeddings(db, embedder.model_name, chunk_rows, vectors)
        await ctx.step("embed", "done", f"{len(vectors)} vectors · {embedder.model_name}", progress=0.9)

    # ---- topics
    await ctx.step("topics", "running", progress=0.91)
    page_count = len(pages)
    topics = await extract_topics(router, title, drafts, lang, page_count)
    async with session_scope() as db:
        tvecs = await embed_texts_cached(db, embedder, [f"{t.name}: {t.summary}" for t in topics]) if topics else []
        for i, (t, v) in enumerate(zip(topics, tvecs, strict=True)):
            db.add(LectureTopic(lecture_id=lecture_id, course_id=course_id, ordinal=i, name=t.name[:300],
                                summary=t.summary, page_start=t.page_start, page_end=t.page_end,
                                embedding_model=embedder.model_name, embedding=v))
        lec = await db.get(Lecture, lecture_id)
        assert lec is not None
        lec.status = "ready"
        lec.language = lang
        lec.language_confidence = conf
        lec.page_count = page_count
        lec.pipeline_version = PIPELINE_VERSION
        lec.meta = {
            "parser": parser_name,
            **({"source_parser": donor_meta.get("parser")} if donor_pages else {}),
            "vision_regions": vision_count,
            "vision_pages": sum(1 for p in pages if p["source"] == "vision"),
            "chunks": len(drafts),
            "topics": len(topics),
            "embedding_model": embedder.model_name,
            "chars": sum(len(p["text"]) for p in pages),
        }
    await ctx.step("topics", "done", f"{len(topics)} topics", progress=1.0)
    return {"lecture_id": str(lecture_id), "chunks": len(drafts), "pages": page_count, "language": lang}


def _hash(s: str) -> str:
    import hashlib

    return hashlib.sha256(s.encode()).hexdigest()


async def _insert_chunk_embeddings(db, model: str, chunks: list[Chunk], vectors: list[list[float]]) -> None:
    if not chunks:
        return
    dim = len(vectors[0])
    await ensure_vector_index(db, model, dim)
    await db.execute(
        text(
            "INSERT INTO chunk_embeddings (id, chunk_id, lecture_id, course_id, page_start, language, model, dim, embedding) "
            "VALUES (:id, :chunk_id, :lecture_id, :course_id, :page_start, :language, :model, :dim, "
            "CAST(CAST(:embedding AS text) AS vector)) ON CONFLICT (chunk_id, model) DO UPDATE SET embedding = EXCLUDED.embedding, dim = EXCLUDED.dim"
        ),
        [
            {"id": uuid.uuid4(), "chunk_id": c.id, "lecture_id": c.lecture_id, "course_id": c.course_id,
             "page_start": c.page_start, "language": c.language, "model": model, "dim": len(v),
             "embedding": to_pgvector(v)}
            for c, v in zip(chunks, vectors, strict=True)
        ],
    )


async def _unload_vision_model(router) -> None:
    client = router.clients.get("ollama")
    spec = router.chain("vision")[0][1]
    if isinstance(client, OllamaClient) and spec.provider == "ollama":
        await client.unload(spec.model)


# --------------------------------------------------------------------------------------- re-embedding
@job_handler("reembed")
async def reembed_job(ctx: JobContext) -> dict:
    """Embed every chunk/topic/bank question of the owner that has no vector for the active model."""
    embedder = get_embedder()
    model = embedder.model_name
    ctx.define_steps([("chunks", "Re-embedding lecture chunks"), ("topics", "Re-embedding topics"),
                      ("bank", "Re-embedding question bank")])
    await ctx.step("chunks", "running", progress=0.02)
    done = 0
    async with session_scope() as db:
        missing = (await db.execute(
            select(Chunk, Lecture.title).join(Lecture, Lecture.id == Chunk.lecture_id)
            .where(Chunk.owner_id == ctx.owner_id,
                   ~select(ChunkEmbedding.id).where(ChunkEmbedding.chunk_id == Chunk.id,
                                                    ChunkEmbedding.model == model).exists())
            .order_by(Chunk.lecture_id, Chunk.ordinal)
        )).all()
        total = len(missing)
        for i in range(0, total, 32):
            part = missing[i : i + 32]
            texts = [ChunkDraft(c.content, c.page_start, c.page_end, c.section_title, c.heading_path).embed_text(t)
                     for c, t in part]
            vecs = await embed_texts_cached(db, embedder, texts)
            await _insert_chunk_embeddings(db, model, [c for c, _ in part], vecs)
            done += len(part)
            await ctx.update(progress=0.05 + 0.75 * done / max(1, total), message=f"{done}/{total} chunks")
    await ctx.step("chunks", "done", f"{total} chunks", progress=0.8)

    await ctx.step("topics", "running")
    async with session_scope() as db:
        topics = (await db.scalars(
            select(LectureTopic).join(Lecture, Lecture.id == LectureTopic.lecture_id)
            .where(Lecture.owner_id == ctx.owner_id,
                   (LectureTopic.embedding_model.is_(None)) | (LectureTopic.embedding_model != model))
        )).all()
        if topics:
            vecs = await embed_texts_cached(db, embedder, [f"{t.name}: {t.summary}" for t in topics])
            for t, v in zip(topics, vecs, strict=True):
                t.embedding, t.embedding_model = v, model
    await ctx.step("topics", "done", f"{len(topics)} topics", progress=0.9)

    await ctx.step("bank", "running")
    async with session_scope() as db:
        qs = (await db.scalars(select(BankQuestion).where(
            BankQuestion.owner_id == ctx.owner_id,
            (BankQuestion.embedding_model.is_(None)) | (BankQuestion.embedding_model != model)))).all()
        if qs:
            vecs = await embed_texts_cached(db, embedder, [q.question for q in qs])
            for q, v in zip(qs, vecs, strict=True):
                q.embedding, q.embedding_model = v, model
    await ctx.step("bank", "done", f"{len(qs)} questions", progress=1.0)
    return {"chunks": total, "topics": len(topics), "bank": len(qs), "model": model}

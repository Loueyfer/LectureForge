from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import Response
from sqlalchemy import func, select

from app.agents.prompts import CONTENT_TYPES
from app.api.deps import DB, CurrentUser, owned_course, owned_generation, owned_item
from app.core.config import get_settings
from app.core.ratelimit import limiter
from app.embeddings.base import get_embedder
from app.models import BankQuestion, Generation, GenerationItem, Job, Lecture
from app.schemas import (
    GenerationDetail,
    GenerationIn,
    GenerationOut,
    GenerationUpdate,
    ItemCreate,
    ItemOut,
    ItemUpdate,
    JobOut,
    RegenerateIn,
    ReorderIn,
)
from app.services.coverage import compute_coverage
from app.services.jobs import enqueue

router = APIRouter(tags=["generations"])


@router.get("/content-types")
async def content_types() -> list[dict]:
    return [{"id": k, "label": v["label"], "kind": v["kind"], "default_item_types": v["default_types"],
             "description": v["desc"]} for k, v in CONTENT_TYPES.items()]


async def _counts(db, gens: list[Generation]) -> list[GenerationOut]:
    ids = [g.id for g in gens]
    counts = dict((await db.execute(select(GenerationItem.generation_id, func.count())
                                    .where(GenerationItem.generation_id.in_(ids), GenerationItem.version == "A")
                                    .group_by(GenerationItem.generation_id))).all()) if ids else {}
    out = []
    for g in gens:
        o = GenerationOut.model_validate(g)
        o.item_count = counts.get(g.id, 0)
        out.append(o)
    return out


@router.get("/generations", response_model=list[GenerationOut])
async def list_generations(user: CurrentUser, db: DB, course_id: uuid.UUID | None = None,
                           limit: int = 50) -> list[GenerationOut]:
    q = select(Generation).where(Generation.owner_id == user.id)
    if course_id:
        q = q.where(Generation.course_id == course_id)
    gens = (await db.scalars(q.order_by(Generation.created_at.desc()).limit(min(limit, 200)))).all()
    return await _counts(db, list(gens))


@router.post("/generations", response_model=GenerationOut, status_code=201)
@limiter.limit(lambda: get_settings().rate_limit_generate)
async def create_generation(request: Request, body: GenerationIn, user: CurrentUser, db: DB) -> GenerationOut:
    course = await owned_course(db, user, body.course_id)
    lecture_ids = list(dict.fromkeys(body.lecture_ids))
    lecs = (await db.scalars(select(Lecture).where(Lecture.id.in_(lecture_ids)))).all()
    if len(lecs) != len(lecture_ids) or any(lec.owner_id != user.id or lec.course_id != course.id for lec in lecs):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lecture not found in this course")
    not_ready = [lec.title for lec in lecs if lec.status != "ready"]
    if not_ready:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Lectures still processing or failed: {', '.join(not_ready)}")
    opts = body.options
    if body.content_type in ("solutions", "rubric"):
        if opts.source_generation_id:
            src = await owned_generation(db, user, opts.source_generation_id)
            if src.course_id != course.id:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Source generation belongs to another course")
        elif not body.prompt.strip():
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "Choose an existing generation or paste the problems into the prompt")
    if opts.include_bank_question_ids:
        n_owned = await db.scalar(select(func.count()).select_from(BankQuestion).where(
            BankQuestion.id.in_(opts.include_bank_question_ids), BankQuestion.owner_id == user.id))
        if n_owned != len(set(opts.include_bank_question_ids)):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Bank question not found")
    label = CONTENT_TYPES[body.content_type]["label"]
    gen = Generation(owner_id=user.id, course_id=course.id, content_type=body.content_type,
                     title=(body.title or f"{label} · {course.title}")[:300],
                     language=(body.language or course.language or "en").lower(), prompt=body.prompt,
                     lecture_ids=lecture_ids, options=opts.model_dump(mode="json"), status="queued")
    db.add(gen)
    await db.flush()
    job = await enqueue(db, user.id, "generate", {"generation_id": str(gen.id)})
    gen.job_id = job.id
    await db.commit()
    await db.refresh(gen)
    return (await _counts(db, [gen]))[0]


@router.get("/generations/{generation_id}", response_model=GenerationDetail)
async def get_generation(generation_id: uuid.UUID, user: CurrentUser, db: DB) -> GenerationDetail:
    gen = await owned_generation(db, user, generation_id)
    items = (await db.scalars(select(GenerationItem).where(GenerationItem.generation_id == gen.id)
                              .order_by(GenerationItem.version, GenerationItem.position))).all()
    job = await db.get(Job, gen.job_id) if gen.job_id else None
    base = GenerationOut.model_validate(gen).model_dump()
    base["item_count"] = sum(1 for i in items if i.version == "A")
    return GenerationDetail(**base, items=[ItemOut.model_validate(i) for i in items],
                            job=JobOut.model_validate(job) if job else None)


@router.patch("/generations/{generation_id}", response_model=GenerationOut)
async def update_generation(generation_id: uuid.UUID, body: GenerationUpdate, user: CurrentUser, db: DB):
    gen = await owned_generation(db, user, generation_id)
    if body.title:
        gen.title = body.title
    await db.commit()
    await db.refresh(gen)
    return (await _counts(db, [gen]))[0]


@router.delete("/generations/{generation_id}", status_code=204)
async def delete_generation(generation_id: uuid.UUID, user: CurrentUser, db: DB) -> None:
    gen = await owned_generation(db, user, generation_id)
    if gen.job_id:
        job = await db.get(Job, gen.job_id)
        if job and job.status in ("queued", "running"):
            job.status = "cancelled"
    await db.delete(gen)
    await db.commit()


# ------------------------------------------------------------------------------------------- items
@router.post("/generations/{generation_id}/items", response_model=ItemOut, status_code=201)
async def add_item(generation_id: uuid.UUID, body: ItemCreate, user: CurrentUser, db: DB) -> GenerationItem:
    gen = await owned_generation(db, user, generation_id)
    pos = (await db.scalar(select(func.coalesce(func.max(GenerationItem.position), 0)).where(
        GenerationItem.generation_id == gen.id, GenerationItem.version == body.version))) + 1
    if body.bank_question_id:
        bq = await db.get(BankQuestion, body.bank_question_id)
        if bq is None or bq.owner_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Bank question not found")
        bq.times_used += 1
        item = GenerationItem(generation_id=gen.id, position=pos, version=body.version, group_key=f"bank-{bq.id}",
                              kind="question", item_type=bq.item_type, topic=bq.topic, question=bq.question,
                              options=bq.options, answer=bq.answer, solution=bq.solution, points=bq.points,
                              difficulty=bq.difficulty, bloom_level=bq.bloom_level, citations=bq.citations,
                              rubric=bq.rubric, validation={"from_bank": True})
    else:
        item = GenerationItem(generation_id=gen.id, position=pos, version=body.version, group_key=f"manual-{uuid.uuid4().hex[:8]}",
                              kind=body.kind, item_type=body.item_type, question=body.question, answer=body.answer,
                              solution=body.solution, points=body.points, validation={"manual": True})
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.patch("/items/{item_id}", response_model=ItemOut)
async def update_item(item_id: uuid.UUID, body: ItemUpdate, user: CurrentUser, db: DB) -> GenerationItem:
    item, _ = await owned_item(db, user, item_id)
    data = body.model_dump(exclude_none=True)
    if "options" in data:
        clean = []
        for i, o in enumerate(data["options"]):
            clean.append({"label": chr(ord("A") + i), "text": str(o.get("text", ""))[:5000],
                          "correct": bool(o.get("correct", False))})
        data["options"] = clean
        if item.item_type in ("multiple_choice", "multiple_select", "true_false"):
            data.setdefault("answer", ", ".join(o["label"] for o in clean if o["correct"]))
    for k, v in data.items():
        setattr(item, k, v)
    await db.commit()
    await db.refresh(item)
    return item


@router.delete("/items/{item_id}", status_code=204)
async def delete_item(item_id: uuid.UUID, user: CurrentUser, db: DB) -> None:
    item, _ = await owned_item(db, user, item_id)
    await db.delete(item)
    await db.commit()


@router.post("/generations/{generation_id}/reorder", status_code=204)
async def reorder_items(generation_id: uuid.UUID, body: ReorderIn, user: CurrentUser, db: DB) -> None:
    gen = await owned_generation(db, user, generation_id)
    items = {i.id: i for i in (await db.scalars(select(GenerationItem).where(
        GenerationItem.generation_id == gen.id, GenerationItem.id.in_(body.item_ids)))).all()}
    if len(items) != len(set(body.item_ids)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Item not found")
    for pos, iid in enumerate(body.item_ids, 1):
        items[iid].position = pos
    await db.commit()


@router.post("/items/{item_id}/regenerate", response_model=JobOut, status_code=202)
@limiter.limit(lambda: get_settings().rate_limit_generate)
async def regenerate_item(request: Request, item_id: uuid.UUID, body: RegenerateIn, user: CurrentUser,
                          db: DB) -> Job:
    item, gen = await owned_item(db, user, item_id)
    job = await enqueue(db, user.id, "regenerate_item", {"item_id": str(item.id), "instruction": body.instruction,
                                                         "generation_id": str(gen.id)})
    await db.commit()
    await db.refresh(job)
    return job


@router.post("/items/{item_id}/revert", response_model=ItemOut)
async def revert_item(item_id: uuid.UUID, user: CurrentUser, db: DB) -> GenerationItem:
    item, _ = await owned_item(db, user, item_id)
    hist = list(item.history or [])
    if not hist:
        raise HTTPException(status.HTTP_409_CONFLICT, "Nothing to revert")
    prev = hist.pop()["previous"]
    for k, v in prev.items():
        setattr(item, k, v)
    item.history = hist
    await db.commit()
    await db.refresh(item)
    return item


# ------------------------------------------------------------------------------------------- coverage
@router.get("/generations/{generation_id}/coverage")
async def generation_coverage(generation_id: uuid.UUID, user: CurrentUser, db: DB) -> dict:
    gen = await owned_generation(db, user, generation_id)
    items = (await db.scalars(select(GenerationItem).where(GenerationItem.generation_id == gen.id,
                                                           GenerationItem.version == "A"))).all()
    result = await compute_coverage(db, get_embedder(), list(gen.lecture_ids), list(items))
    await db.commit()  # persist refreshed topic vectors
    return result


@router.get("/courses/{course_id}/coverage")
async def course_coverage(course_id: uuid.UUID, user: CurrentUser, db: DB) -> dict:
    course = await owned_course(db, user, course_id)
    lecture_ids = list((await db.scalars(select(Lecture.id).where(Lecture.course_id == course.id,
                                                                  Lecture.status == "ready"))).all())
    items = (await db.scalars(select(GenerationItem).join(Generation).where(
        Generation.course_id == course.id, Generation.status == "ready", GenerationItem.version == "A"))).all()
    result = await compute_coverage(db, get_embedder(), lecture_ids, list(items))
    await db.commit()
    return result


# ------------------------------------------------------------------------------------------- export
@router.get("/generations/{generation_id}/export")
async def export_generation(generation_id: uuid.UUID, user: CurrentUser, db: DB,
                            variant: Literal["student", "key"] = "student", version: str = "A") -> Response:
    from app.export.typst_export import render_generation_pdf

    gen = await owned_generation(db, user, generation_id)
    if gen.status != "ready":
        raise HTTPException(status.HTTP_409_CONFLICT, "Generation is not ready yet")
    items = (await db.scalars(select(GenerationItem).where(GenerationItem.generation_id == gen.id)
                              .order_by(GenerationItem.version, GenerationItem.position))).all()
    versions = sorted({i.version for i in items}) or ["A"]
    if version != "all" and version not in versions:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown version {version}")
    selected = versions if version == "all" else [version]
    course = await owned_course(db, user, gen.course_id)
    pdf = await render_generation_pdf(gen, course, list(items), user, variant=variant, versions=selected)
    suffix = "answer-key" if variant == "key" else "student"
    vtag = "" if len(versions) == 1 else f"-{version}"
    safe = "".join(ch if ch.isalnum() or ch in "-_ " else "_" for ch in gen.title)[:80].strip().replace(" ", "_")
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{safe or "export"}{vtag}-{suffix}.pdf"'})

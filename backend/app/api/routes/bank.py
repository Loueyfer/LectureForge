from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, or_, select, text

from app.api.deps import DB, CurrentUser, owned_item
from app.embeddings.base import get_embedder, to_pgvector
from app.embeddings.store import embed_texts_cached
from app.models import BankQuestion, Generation
from app.schemas import BankQuestionOut, BankSaveIn, BankUpdate

router = APIRouter(prefix="/bank", tags=["question bank"])


@router.get("", response_model=list[BankQuestionOut])
async def list_bank(user: CurrentUser, db: DB, q: str = "", course_id: uuid.UUID | None = None,
                    item_type: str | None = None, difficulty: str | None = None, tag: str | None = None,
                    semantic: bool = False, limit: int = 100) -> list[BankQuestion]:
    stmt = select(BankQuestion).where(BankQuestion.owner_id == user.id)
    if course_id:
        stmt = stmt.where(BankQuestion.course_id == course_id)
    if item_type:
        stmt = stmt.where(BankQuestion.item_type == item_type)
    if difficulty:
        stmt = stmt.where(BankQuestion.difficulty == difficulty)
    if tag:
        stmt = stmt.where(BankQuestion.tags.any(tag))
    limit = min(limit, 300)
    if q.strip() and semantic:
        emb = get_embedder()
        vec = await emb.embed_query(q)
        ids = (await db.execute(text(
            "SELECT id FROM bank_questions WHERE owner_id = :o AND embedding_model = :m AND vector_dims(embedding) = :d "
            "ORDER BY embedding <=> CAST(CAST(:v AS text) AS vector) LIMIT :k"),
            {"o": user.id, "m": emb.model_name, "d": len(vec), "v": to_pgvector(vec), "k": limit})).scalars().all()
        rows = {r.id: r for r in (await db.scalars(stmt.where(BankQuestion.id.in_(ids)))).all()}
        return [rows[i] for i in ids if i in rows]
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(BankQuestion.question.ilike(like), BankQuestion.topic.ilike(like),
                              BankQuestion.answer.ilike(like)))
    return list((await db.scalars(stmt.order_by(BankQuestion.created_at.desc()).limit(limit))).all())


@router.get("/tags", response_model=list[str])
async def bank_tags(user: CurrentUser, db: DB) -> list[str]:
    rows = await db.execute(select(func.unnest(BankQuestion.tags)).where(BankQuestion.owner_id == user.id).distinct())
    return sorted(r[0] for r in rows.all() if r[0])


@router.post("", response_model=BankQuestionOut, status_code=201)
async def save_to_bank(body: BankSaveIn, user: CurrentUser, db: DB) -> BankQuestion:
    item, gen = await owned_item(db, user, body.item_id)
    if item.kind != "question":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only questions can be saved to the bank")
    existing = await db.scalar(select(BankQuestion).where(BankQuestion.owner_id == user.id,
                                                          BankQuestion.source_item_id == item.id))
    emb = get_embedder()
    vec = (await embed_texts_cached(db, emb, [item.question]))[0]
    g: Generation = gen
    fields = dict(course_id=g.course_id, item_type=item.item_type, topic=item.topic, question=item.question,
                  options=item.options, answer=item.answer, solution=item.solution, points=item.points,
                  difficulty=item.difficulty, bloom_level=item.bloom_level, language=g.language,
                  tags=[t.strip()[:40] for t in body.tags if t.strip()], citations=item.citations, rubric=item.rubric,
                  source_item_id=item.id, embedding=vec, embedding_model=emb.model_name)
    if existing:
        for k, v in fields.items():
            setattr(existing, k, v)
        bq = existing
    else:
        bq = BankQuestion(owner_id=user.id, **fields)
        db.add(bq)
    await db.commit()
    await db.refresh(bq)
    return bq


@router.patch("/{question_id}", response_model=BankQuestionOut)
async def update_bank(question_id: uuid.UUID, body: BankUpdate, user: CurrentUser, db: DB) -> BankQuestion:
    bq = await db.get(BankQuestion, question_id)
    if bq is None or bq.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bank question not found")
    data = body.model_dump(exclude_none=True)
    for k, v in data.items():
        setattr(bq, k, v)
    if "question" in data:
        emb = get_embedder()
        bq.embedding = (await embed_texts_cached(db, emb, [bq.question]))[0]
        bq.embedding_model = emb.model_name
    await db.commit()
    await db.refresh(bq)
    return bq


@router.delete("/{question_id}", status_code=204)
async def delete_bank(question_id: uuid.UUID, user: CurrentUser, db: DB) -> None:
    bq = await db.get(BankQuestion, question_id)
    if bq is None or bq.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bank question not found")
    await db.delete(bq)
    await db.commit()

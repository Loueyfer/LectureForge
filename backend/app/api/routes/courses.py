from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, owned_course
from app.models import Course, Generation, Lecture
from app.schemas import CourseIn, CourseOut, CourseUpdate

router = APIRouter(prefix="/courses", tags=["courses"])


async def _with_counts(db, courses: list[Course]) -> list[CourseOut]:
    if not courses:
        return []
    ids = [c.id for c in courses]
    lc = dict((await db.execute(select(Lecture.course_id, func.count()).where(Lecture.course_id.in_(ids))
                                .group_by(Lecture.course_id))).all())
    gc = dict((await db.execute(select(Generation.course_id, func.count()).where(Generation.course_id.in_(ids))
                                .group_by(Generation.course_id))).all())
    out = []
    for c in courses:
        o = CourseOut.model_validate(c)
        o.lecture_count, o.generation_count = lc.get(c.id, 0), gc.get(c.id, 0)
        out.append(o)
    return out


@router.get("", response_model=list[CourseOut])
async def list_courses(user: CurrentUser, db: DB) -> list[CourseOut]:
    courses = (await db.scalars(select(Course).where(Course.owner_id == user.id)
                                .order_by(Course.updated_at.desc()))).all()
    return await _with_counts(db, list(courses))


@router.post("", response_model=CourseOut, status_code=201)
async def create_course(body: CourseIn, user: CurrentUser, db: DB) -> CourseOut:
    c = Course(owner_id=user.id, **body.model_dump())
    db.add(c)
    await db.commit()
    await db.refresh(c)
    return (await _with_counts(db, [c]))[0]


@router.get("/{course_id}", response_model=CourseOut)
async def get_course(course_id: uuid.UUID, user: CurrentUser, db: DB) -> CourseOut:
    c = await owned_course(db, user, course_id)
    return (await _with_counts(db, [c]))[0]


@router.patch("/{course_id}", response_model=CourseOut)
async def update_course(course_id: uuid.UUID, body: CourseUpdate, user: CurrentUser, db: DB) -> CourseOut:
    c = await owned_course(db, user, course_id)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(c, k, v)
    await db.commit()
    await db.refresh(c)
    return (await _with_counts(db, [c]))[0]


@router.delete("/{course_id}", status_code=204)
async def delete_course(course_id: uuid.UUID, user: CurrentUser, db: DB) -> None:
    c = await owned_course(db, user, course_id)
    await db.delete(c)
    await db.commit()

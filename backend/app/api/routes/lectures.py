from __future__ import annotations

import uuid

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, owned_course, owned_lecture
from app.core.ratelimit import limiter
from app.models import Job, Lecture, LecturePage, LectureTopic
from app.schemas import JobOut, LectureOut, LectureUpdate, PageOut, TopicOut, UploadResult
from app.services.jobs import enqueue
from app.services.storage import read_validated_pdf, resolve_stored, safe_filename, store_pdf

router = APIRouter(tags=["lectures"])


@router.get("/courses/{course_id}/lectures", response_model=list[LectureOut])
async def list_lectures(course_id: uuid.UUID, user: CurrentUser, db: DB) -> list[Lecture]:
    await owned_course(db, user, course_id)
    return list((await db.scalars(select(Lecture).where(Lecture.course_id == course_id)
                                  .order_by(Lecture.position, Lecture.created_at))).all())


@router.post("/courses/{course_id}/lectures", response_model=UploadResult, status_code=201)
@limiter.limit("60/minute")
async def upload_lecture(request: Request, course_id: uuid.UUID, user: CurrentUser, db: DB,
                         file: UploadFile = File(...), title: str | None = Form(default=None)) -> UploadResult:
    course = await owned_course(db, user, course_id)
    data, sha = await read_validated_pdf(file)
    existing = await db.scalar(select(Lecture).where(Lecture.course_id == course.id, Lecture.file_sha256 == sha))
    if existing is not None:  # unchanged file: never re-process
        return UploadResult(lecture=LectureOut.model_validate(existing), duplicate=True)
    path = store_pdf(user.id, course.id, sha, data)
    filename = safe_filename(file.filename or "lecture.pdf")
    position = (await db.scalar(select(func.coalesce(func.max(Lecture.position), -1))
                                .where(Lecture.course_id == course.id))) + 1
    lec = Lecture(owner_id=user.id, course_id=course.id, title=(title or filename.rsplit(".", 1)[0])[:300],
                  filename=filename, file_path=str(path), file_sha256=sha, file_size=len(data), position=position,
                  status="pending", meta={})
    db.add(lec)
    await db.flush()
    job = await enqueue(db, user.id, "ingest", {"lecture_id": str(lec.id)})
    lec.job_id = job.id
    await db.commit()
    await db.refresh(lec)
    return UploadResult(lecture=LectureOut.model_validate(lec))


@router.get("/lectures/{lecture_id}", response_model=LectureOut)
async def get_lecture(lecture_id: uuid.UUID, user: CurrentUser, db: DB) -> Lecture:
    return await owned_lecture(db, user, lecture_id)


@router.patch("/lectures/{lecture_id}", response_model=LectureOut)
async def update_lecture(lecture_id: uuid.UUID, body: LectureUpdate, user: CurrentUser, db: DB) -> Lecture:
    lec = await owned_lecture(db, user, lecture_id)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(lec, k, v)
    await db.commit()
    await db.refresh(lec)
    return lec


@router.delete("/lectures/{lecture_id}", status_code=204)
async def delete_lecture(lecture_id: uuid.UUID, user: CurrentUser, db: DB) -> None:
    lec = await owned_lecture(db, user, lecture_id)
    await db.delete(lec)
    await db.commit()


@router.post("/lectures/{lecture_id}/reprocess", response_model=LectureOut)
async def reprocess_lecture(lecture_id: uuid.UUID, user: CurrentUser, db: DB) -> Lecture:
    lec = await owned_lecture(db, user, lecture_id)
    if lec.status in ("pending", "processing"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Lecture is already being processed")
    lec.status, lec.error, lec.pipeline_version = "pending", None, None
    job = await enqueue(db, user.id, "ingest", {"lecture_id": str(lec.id)})
    lec.job_id = job.id
    await db.commit()
    await db.refresh(lec)
    return lec


@router.get("/lectures/{lecture_id}/file")
async def lecture_file(lecture_id: uuid.UUID, user: CurrentUser, db: DB) -> FileResponse:
    lec = await owned_lecture(db, user, lecture_id)
    path = resolve_stored(lec.file_path)
    if not path.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    return FileResponse(path, media_type="application/pdf", filename=lec.filename,
                        content_disposition_type="inline")


@router.get("/lectures/{lecture_id}/pages", response_model=list[PageOut])
async def lecture_pages(lecture_id: uuid.UUID, user: CurrentUser, db: DB, page: int | None = None) -> list:
    await owned_lecture(db, user, lecture_id)
    q = select(LecturePage).where(LecturePage.lecture_id == lecture_id)
    if page is not None:
        q = q.where(LecturePage.page_number == page)
    return list((await db.scalars(q.order_by(LecturePage.page_number))).all())


@router.get("/lectures/{lecture_id}/topics", response_model=list[TopicOut])
async def lecture_topics(lecture_id: uuid.UUID, user: CurrentUser, db: DB) -> list:
    await owned_lecture(db, user, lecture_id)
    return list((await db.scalars(select(LectureTopic).where(LectureTopic.lecture_id == lecture_id)
                                  .order_by(LectureTopic.ordinal))).all())


@router.post("/lectures/reembed", response_model=JobOut, status_code=202)
async def reembed_all(user: CurrentUser, db: DB) -> Job:
    """Re-embed all of the professor's material with the currently configured embedding model."""
    job = await enqueue(db, user.id, "reembed", {})
    await db.commit()
    await db.refresh(job)
    return job

from __future__ import annotations

import asyncio
import json
import uuid

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select, update

from app.api.deps import DB, CurrentUser
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import Job
from app.schemas import JobOut

router = APIRouter(prefix="/jobs", tags=["jobs"])


async def _owned_job(db, user, job_id: uuid.UUID) -> Job:
    job = await db.get(Job, job_id)
    if job is None or job.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    return job


@router.get("", response_model=list[JobOut])
async def list_jobs(user: CurrentUser, db: DB, active: bool = False, limit: int = 30) -> list[Job]:
    q = select(Job).where(Job.owner_id == user.id)
    if active:
        q = q.where(Job.status.in_(["queued", "running"]))
    return list((await db.scalars(q.order_by(Job.created_at.desc()).limit(min(limit, 100)))).all())


@router.get("/{job_id}", response_model=JobOut)
async def get_job(job_id: uuid.UUID, user: CurrentUser, db: DB) -> Job:
    return await _owned_job(db, user, job_id)


@router.post("/{job_id}/cancel", response_model=JobOut)
async def cancel_job(job_id: uuid.UUID, user: CurrentUser, db: DB) -> Job:
    job = await _owned_job(db, user, job_id)
    if job.status in ("queued", "running"):
        await db.execute(update(Job).where(Job.id == job.id).values(status="cancelled", message="Cancelled",
                                                                    finished_at=utcnow()))
        await db.commit()
        await db.refresh(job)
    return job


@router.get("/{job_id}/events")
async def job_events(job_id: uuid.UUID, request: Request, user: CurrentUser, db: DB) -> StreamingResponse:
    """Server-Sent Events stream of job progress (the UI can also simply poll GET /jobs/{id})."""
    await _owned_job(db, user, job_id)

    async def gen():
        last = None
        while not await request.is_disconnected():
            async with session_scope() as s:
                job = await s.get(Job, job_id)
                payload = JobOut.model_validate(job).model_dump(mode="json") if job else None
            if payload != last:
                last = payload
                yield f"data: {json.dumps(payload)}\n\n"
            if payload is None or payload["status"] in ("succeeded", "failed", "cancelled"):
                break
            await asyncio.sleep(1.0)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

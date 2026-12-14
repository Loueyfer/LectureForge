"""Postgres-backed background job queue.

* Jobs are rows in `jobs`; workers claim them with FOR UPDATE SKIP LOCKED (safe with several workers).
* Progress (stage, %, message, step list) is written to the row and polled by the UI.
* GPU-heavy jobs hold a Postgres advisory lock so ingestion and generation never use the GPU at the same
  time (12 GB VRAM cannot hold the vision model, the text model and the embedder at once).
"""

from __future__ import annotations

import asyncio
import logging
import time
import traceback
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.base import utcnow
from app.db.session import get_engine, session_scope
from app.llm.base import CallContext, call_context
from app.models import Job

log = logging.getLogger(__name__)
GPU_LOCK_KEY = 0x4C46_4750  # "LFGP"
HEARTBEAT_S = 30
ORPHAN_AFTER_S = 120


class JobCancelled(Exception):
    pass


@dataclass
class JobSpec:
    handler: Callable[[JobContext], Awaitable[dict[str, Any] | None]]
    on_failure: Callable[[JobContext, str], Awaitable[None]] | None = None
    needs_gpu: bool = True


HANDLERS: dict[str, JobSpec] = {}


def job_handler(kind: str, *, needs_gpu: bool = True,
                on_failure: Callable[[JobContext, str], Awaitable[None]] | None = None):
    def deco(fn):
        HANDLERS[kind] = JobSpec(fn, on_failure, needs_gpu)
        return fn

    return deco


class JobContext:
    def __init__(self, job: Job):
        self.job_id: uuid.UUID = job.id
        self.owner_id: uuid.UUID = job.owner_id
        self.kind: str = job.kind
        self.payload: dict[str, Any] = dict(job.payload or {})
        self.steps: list[dict[str, Any]] = list(job.steps or [])
        self._last_write = 0.0
        self._stage = ""

    async def update(self, *, stage: str | None = None, progress: float | None = None, message: str | None = None,
                     force: bool = False) -> None:
        now = time.monotonic()
        stage_changed = stage is not None and stage != self._stage
        if not (force or stage_changed) and now - self._last_write < 0.4:
            return
        self._last_write = now
        values: dict[str, Any] = {"updated_at": utcnow(), "steps": self.steps}
        if stage is not None:
            values["stage"] = stage
            self._stage = stage
        if progress is not None:
            values["progress"] = max(0.0, min(1.0, progress))
        if message is not None:
            values["message"] = message[:2000]
        async with session_scope() as db:
            status = await db.scalar(select(Job.status).where(Job.id == self.job_id))
            if status == "cancelled":
                raise JobCancelled()
            await db.execute(update(Job).where(Job.id == self.job_id).values(**values))

    def define_steps(self, steps: list[tuple[str, str]]) -> None:
        self.steps = [{"key": k, "label": label, "status": "pending", "detail": ""} for k, label in steps]

    async def step(self, key: str, status: str = "running", detail: str = "", *, progress: float | None = None,
                   message: str | None = None) -> None:
        for s in self.steps:
            if s["key"] == key:
                s["status"] = status
                s["detail"] = detail
        await self.update(stage=key if status == "running" else None, progress=progress,
                          message=message if message is not None else detail, force=True)


async def enqueue(db: AsyncSession, owner_id: uuid.UUID, kind: str, payload: dict[str, Any]) -> Job:
    if kind not in HANDLERS:
        import app.services.registry  # noqa: F401  (registers handlers)
    job = Job(owner_id=owner_id, kind=kind, payload=payload, status="queued", stage="queued",
              message="Waiting for a worker…")
    db.add(job)
    await db.flush()
    return job


class Worker:
    def __init__(self, concurrency: int | None = None):
        s = get_settings()
        self.concurrency = concurrency or s.worker_concurrency
        self.poll = s.job_poll_interval_s
        self.gpu_exclusive = s.gpu_exclusive_jobs
        self._stop = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()
        self._local_gpu = asyncio.Lock()

    def stop(self) -> None:
        self._stop.set()

    async def recover_orphans(self) -> None:
        """Re-queue jobs left 'running' by a crashed worker (no heartbeat for ORPHAN_AFTER_S)."""
        async with session_scope() as db:
            await db.execute(
                update(Job)
                .where(Job.status == "running", Job.updated_at < utcnow() - timedelta(seconds=ORPHAN_AFTER_S))
                .values(status="queued", stage="queued", message="Re-queued after worker restart")
            )

    async def schedule_reembedding(self) -> None:
        """If the configured embedding model changed, queue one re-embed job per affected professor."""
        from app.embeddings.base import get_embedder

        try:
            model = get_embedder().model_name
            async with session_scope() as db:
                owners = (await db.execute(text(
                    "SELECT DISTINCT c.owner_id FROM chunks c WHERE NOT EXISTS (SELECT 1 FROM chunk_embeddings e "
                    "WHERE e.chunk_id = c.id AND e.model = :m) AND NOT EXISTS (SELECT 1 FROM jobs j WHERE "
                    "j.owner_id = c.owner_id AND j.kind = 'reembed' AND j.status IN ('queued', 'running'))"),
                    {"m": model})).scalars().all()
                for owner in owners:
                    await enqueue(db, owner, "reembed", {"reason": f"embedding model changed to {model}"})
            if owners:
                log.info("queued re-embedding for %d professor(s) (model %s)", len(owners), model)
        except Exception as e:  # noqa: BLE001
            log.warning("could not check embeddings: %s", e)

    async def claim(self) -> uuid.UUID | None:
        async with session_scope() as db:
            row = await db.execute(
                text(
                    "UPDATE jobs SET status='running', started_at=now(), updated_at=now(), attempts=attempts+1, "
                    "message='Starting…' WHERE id = (SELECT id FROM jobs WHERE status='queued' "
                    "ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING id"
                )
            )
            r = row.first()
            return r[0] if r else None

    async def run(self) -> None:
        import app.services.registry  # noqa: F401

        await self.recover_orphans()
        await self.schedule_reembedding()
        sem = asyncio.Semaphore(self.concurrency)
        log.info("worker started (concurrency=%d, gpu_exclusive=%s)", self.concurrency, self.gpu_exclusive)
        last_recovery = time.monotonic()
        while not self._stop.is_set():
            if time.monotonic() - last_recovery > 60:
                last_recovery = time.monotonic()
                try:
                    await self.recover_orphans()
                except Exception as e:  # noqa: BLE001
                    log.warning("orphan recovery failed: %s", e)
            await sem.acquire()
            try:
                job_id = await self.claim()
            except Exception as e:  # noqa: BLE001 (DB not ready yet, etc.)
                log.warning("job claim failed: %s", e)
                job_id = None
            if job_id is None:
                sem.release()
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self.poll)
                except TimeoutError:
                    pass
                continue
            task = asyncio.create_task(self._run_one(job_id, sem))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        for t in list(self._tasks):
            t.cancel()

    async def _run_one(self, job_id: uuid.UUID, sem: asyncio.Semaphore) -> None:
        try:
            await run_job(job_id, gpu_lock=self._gpu_lock if self.gpu_exclusive else None)
        finally:
            sem.release()

    async def _gpu_lock(self, ctx: JobContext):
        return _GpuLock(ctx, self._local_gpu)


class _GpuLock:
    """In-process asyncio lock + cross-process Postgres advisory lock."""

    def __init__(self, ctx: JobContext, local: asyncio.Lock):
        self.ctx, self.local, self.conn = ctx, local, None

    async def __aenter__(self):
        waited = False
        while True:
            if not self.local.locked():
                await self.local.acquire()
                conn = await get_engine().connect()
                got = (await conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": GPU_LOCK_KEY})).scalar()
                if got:
                    self.conn = conn
                    return self
                await conn.close()
                self.local.release()
            if not waited:
                waited = True
                await self.ctx.update(stage="waiting", message="Waiting for the GPU (another job is running)…",
                                      force=True)
            await asyncio.sleep(1.5)

    async def __aexit__(self, *exc):
        try:
            if self.conn is not None:
                await self.conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": GPU_LOCK_KEY})
                await self.conn.commit()
                await self.conn.close()
        finally:
            self.local.release()


async def run_job(job_id: uuid.UUID, gpu_lock=None) -> None:
    import app.services.registry  # noqa: F401

    async with session_scope() as db:
        job = await db.get(Job, job_id)
        if job is None:
            return
        ctx = JobContext(job)
    spec = HANDLERS.get(ctx.kind)
    token = call_context.set(CallContext(owner_id=ctx.owner_id, job_id=ctx.job_id,
                                         generation_id=_uuid_or_none(ctx.payload.get("generation_id"))))
    beat = asyncio.create_task(_heartbeat(job_id))
    try:
        if spec is None:
            raise RuntimeError(f"no handler for job kind '{ctx.kind}'")
        if gpu_lock is not None and spec.needs_gpu:
            async with await gpu_lock(ctx):
                result = await spec.handler(ctx)
        else:
            result = await spec.handler(ctx)
        async with session_scope() as db:
            await db.execute(update(Job).where(Job.id == job_id).values(
                status="succeeded", progress=1.0, stage="done", message="Done", result=result or {},
                steps=ctx.steps, finished_at=utcnow(), updated_at=utcnow()))
    except (JobCancelled, asyncio.CancelledError):
        log.info("job %s cancelled", job_id)
        if spec and spec.on_failure:
            await _safe_failure(spec, ctx, "Cancelled")
        async with session_scope() as db:
            await db.execute(update(Job).where(Job.id == job_id).values(
                status="cancelled", finished_at=utcnow(), message="Cancelled", updated_at=utcnow()))
    except Exception as e:  # noqa: BLE001
        log.error("job %s (%s) failed: %s\n%s", job_id, ctx.kind, e, traceback.format_exc())
        msg = f"{type(e).__name__}: {e}"[:2000]
        for s in ctx.steps:
            if s["status"] == "running":
                s["status"] = "failed"
        if spec and spec.on_failure:
            await _safe_failure(spec, ctx, msg)
        async with session_scope() as db:
            await db.execute(update(Job).where(Job.id == job_id).values(
                status="failed", error=msg, message=msg[:300], steps=ctx.steps, finished_at=utcnow(),
                updated_at=utcnow()))
    finally:
        beat.cancel()
        call_context.reset(token)


async def _heartbeat(job_id: uuid.UUID) -> None:
    """Keeps updated_at fresh while a job runs (long LLM calls do not report progress)."""
    while True:
        await asyncio.sleep(HEARTBEAT_S)
        try:
            async with session_scope() as db:
                await db.execute(update(Job).where(Job.id == job_id, Job.status == "running")
                                 .values(updated_at=utcnow()))
        except Exception as e:  # noqa: BLE001
            log.debug("heartbeat failed: %s", e)


async def _safe_failure(spec: JobSpec, ctx: JobContext, msg: str) -> None:
    try:
        await spec.on_failure(ctx, msg)  # type: ignore[misc]
    except Exception:  # noqa: BLE001
        log.exception("on_failure handler crashed")


def _uuid_or_none(v: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.api.routes import auth, bank, courses, generations, jobs, lectures, system
from app.core.config import get_settings
from app.core.ratelimit import limiter
from app.db.session import dispose_engine

settings = get_settings()
logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for noisy in ("httpx", "httpcore", "docling", "RapidOCR"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
log = logging.getLogger("lectureforge")


@asynccontextmanager
async def lifespan(app: FastAPI):
    worker_task = None
    worker = None
    if settings.embedded_worker:
        from app.services.jobs import Worker

        worker = Worker()
        worker_task = asyncio.create_task(worker.run())
        log.info("embedded background worker started")
    yield
    if worker is not None and worker_task is not None:
        worker.stop()
        try:
            await asyncio.wait_for(worker_task, timeout=5)
        except (TimeoutError, asyncio.CancelledError):
            pass
    from app.llm.router import get_router

    await get_router().aclose()
    await dispose_engine()


app = FastAPI(title="LectureForge API", version="0.1.0", lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json")
app.state.limiter = limiter
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(
    CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
)


@app.exception_handler(RateLimitExceeded)
async def _rate_limited(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    return JSONResponse({"detail": f"Rate limit exceeded: {exc.detail}"}, status_code=429)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return response


for r in (auth.router, courses.router, lectures.router, jobs.router, generations.router, bank.router, system.router):
    app.include_router(r, prefix="/api")

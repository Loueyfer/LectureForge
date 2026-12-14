from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import func, select, text

from app.api.deps import DB, CurrentUser
from app.embeddings.base import get_embedder
from app.llm.config import get_models_config
from app.llm.router import get_router
from app.models import Course, Generation, Job, Lecture, LLMUsage

router = APIRouter(tags=["system"])


@router.get("/health")
async def health(db: DB) -> dict:
    await db.execute(text("SELECT 1"))
    return {"status": "ok"}


@router.get("/system/models")
async def models_status(user: CurrentUser) -> dict:
    """Routing table and provider availability (for the settings page)."""
    router_ = get_router()
    mc = get_models_config()
    status: dict[str, dict] = {}
    for name, client in router_.clients.items():
        info: dict = {"configured": getattr(client, "configured", True)}
        try:
            info["models"] = await client.list_models() if hasattr(client, "list_models") else []
            info["reachable"] = True
        except Exception as e:  # noqa: BLE001
            info["reachable"], info["error"] = False, str(e)[:200]
        status[name] = info
    return {
        "providers": status,
        "agents": {a: {"chain": router_.describe(a), "model": r.model, "fallback": r.fallback}
                   for a, r in mc.agents.items()},
        "embeddings": {"backend": mc.embeddings.backend, "model": get_embedder().model_name},
        "reranker": {"backend": mc.reranker.backend, "model": mc.reranker.model},
    }


@router.get("/stats")
async def stats(user: CurrentUser, db: DB) -> dict:
    async def count(model, *where):
        return await db.scalar(select(func.count()).select_from(model).where(*where))

    usage = (await db.execute(
        select(LLMUsage.agent, LLMUsage.provider, LLMUsage.model, func.count(), func.sum(LLMUsage.prompt_tokens),
               func.sum(LLMUsage.completion_tokens), func.count().filter(LLMUsage.success.is_(False)))
        .where(LLMUsage.owner_id == user.id).group_by(LLMUsage.agent, LLMUsage.provider, LLMUsage.model))).all()
    return {
        "courses": await count(Course, Course.owner_id == user.id),
        "lectures": await count(Lecture, Lecture.owner_id == user.id),
        "generations": await count(Generation, Generation.owner_id == user.id),
        "active_jobs": await count(Job, Job.owner_id == user.id, Job.status.in_(["queued", "running"])),
        "usage": [{"agent": a, "provider": p, "model": m, "calls": c, "prompt_tokens": int(pt or 0),
                   "completion_tokens": int(ct or 0), "failures": int(f or 0)} for a, p, m, c, pt, ct, f in usage],
    }

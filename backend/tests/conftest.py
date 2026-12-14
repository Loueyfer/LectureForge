from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
_base_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get(
    "DATABASE_URL", "postgresql+asyncpg://lectureforge:lectureforge@localhost:5433/lectureforge")
TEST_DB = "lectureforge_test"
TEST_URL = _base_url.rsplit("/", 1)[0] + f"/{TEST_DB}"

os.environ.update({
    "ENV": "test",
    "DATABASE_URL": TEST_URL,
    "STORAGE_DIR": tempfile.mkdtemp(prefix="lf-test-"),
    "EMBEDDED_WORKER": "false",
    "MODELS_CONFIG_PATH": str(BACKEND / "tests" / "models.test.yaml"),
    "SECRET_KEY": "test-secret-key-0123456789-abcdefghijkl",
    "GPU_EXCLUSIVE_JOBS": "false",
})
os.environ.pop("GEMINI_API_KEY", None)

import httpx  # noqa: E402

from app.embeddings.base import HashingEmbedder, set_embedder  # noqa: E402
from app.llm.config import get_models_config  # noqa: E402
from app.llm.fake import FakeLLMClient  # noqa: E402
from app.llm.router import LLMRouter, UsageSink, set_router  # noqa: E402
from app.retrieval.hybrid import set_translator  # noqa: E402
from app.retrieval.rerank import NoopReranker, set_reranker  # noqa: E402
from tests.fake_llm import ScriptedLLM  # noqa: E402


async def _recreate_db() -> None:
    import asyncpg

    admin = _base_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{TEST_DB}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session", autouse=True)
def database():
    asyncio.run(_recreate_db())
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, check=True,
                   env={**os.environ}, capture_output=True)
    yield


@pytest.fixture(autouse=True)
def llm() -> ScriptedLLM:
    scripted = ScriptedLLM()
    client = FakeLLMClient(scripted)
    set_router(LLMRouter(get_models_config(), {"fake": client}, usage=UsageSink()))
    set_embedder(HashingEmbedder())
    set_reranker(NoopReranker())
    set_translator(None)
    return scripted


@pytest.fixture
async def client():
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def register(client: httpx.AsyncClient, email: str | None = None) -> dict[str, str]:
    email = email or f"prof-{uuid.uuid4().hex[:8]}@uni.example"
    r = await client.post("/api/auth/register", json={"email": email, "password": "S3cure-passw0rd",
                                                      "full_name": "Prof. Test"})
    assert r.status_code == 201, r.text
    client.cookies.clear()  # tests authenticate with bearer tokens
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def run_jobs(max_jobs: int = 50) -> int:
    """Run queued jobs synchronously (what the background worker does)."""
    from app.services.jobs import Worker, run_job

    w = Worker(concurrency=1)
    n = 0
    while n < max_jobs:
        job_id = await w.claim()
        if job_id is None:
            return n
        await run_job(job_id)
        n += 1
    return n


async def create_course(client, headers, language: str = "en", title: str = "Machine Learning") -> dict:
    r = await client.post("/api/courses", json={"title": title, "code": "ML101", "language": language},
                          headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


async def upload(client, headers, course_id: str, data: bytes, name: str = "lecture.pdf") -> dict:
    r = await client.post(f"/api/courses/{course_id}/lectures", files={"file": (name, data, "application/pdf")},
                          headers=headers)
    assert r.status_code == 201, r.text
    return r.json()

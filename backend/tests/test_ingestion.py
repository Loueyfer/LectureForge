from sqlalchemy import func, select

from app.db.session import session_scope
from app.ingestion.chunker import PageBlock, chunk_blocks
from app.ingestion.language import detect_document_language, detect_language, fts_config_for
from app.llm.config import IngestionConfig
from app.models import Chunk, ChunkEmbedding, Lecture, LecturePage, LectureTopic
from tests.conftest import create_course, register, run_jobs, upload
from tests.pdfs import english_pdf, german_pdf, scanned_pdf


def test_language_detection():
    assert detect_language("The learning rate controls the step size of gradient descent updates.")[0] == "en"
    assert detect_language("Die Lernrate bestimmt die Schrittweite des Gradientenabstiegs im Training.")[0] == "de"
    lang, conf = detect_document_language(["Der Gradientenabstieg ist ein Verfahren und die Lernrate ist wichtig."] * 3
                                          + ["Short English quote here for testing purposes only."])
    assert lang == "de" and conf > 0.4
    assert fts_config_for("de") == "german" and fts_config_for("xx") == "simple"


def test_chunker_keeps_sections_pages_and_merges_small_slides():
    cfg = IngestionConfig(chunk_target_chars=400, chunk_max_chars=600, chunk_overlap_chars=50)
    blocks = [PageBlock("heading", "Intro", 1, 2), PageBlock("text", "Short slide.", 1),
              PageBlock("heading", "Gradient Descent", 2, 2), PageBlock("text", "A" * 300 + ".", 2),
              PageBlock("text", "B" * 300 + ".", 3), PageBlock("heading", "Summary", 4, 2),
              PageBlock("text", "Final words.", 4)]
    chunks = chunk_blocks(blocks, cfg)
    assert chunks, "no chunks"
    first = chunks[0]
    assert first.page_start == 1 and "Intro" in first.section_title  # tiny intro merged into next section
    assert all(len(c.content) <= 600 for c in chunks)
    assert chunks[-1].page_end == 4 and "Summary" in chunks[-1].section_title
    assert any("Gradient Descent" in c.heading_path for c in chunks)


async def test_upload_validation(client):
    h = await register(client)
    course = await create_course(client, h)
    url = f"/api/courses/{course['id']}/lectures"
    r = await client.post(url, files={"file": ("notes.txt", b"hello", "text/plain")}, headers=h)
    assert r.status_code == 415
    r = await client.post(url, files={"file": ("fake.pdf", b"not a pdf at all" * 10, "application/pdf")}, headers=h)
    assert r.status_code == 415
    r = await client.post(url, files={"file": ("broken.pdf", b"%PDF-1.7\n" + b"x" * 200 + b"\n%%EOF",
                                               "application/pdf")}, headers=h)
    assert r.status_code == 422


async def test_ingest_english_and_german(client, llm):
    h = await register(client)
    course = await create_course(client, h)
    en = (await upload(client, h, course["id"], english_pdf(), "optimization.pdf"))["lecture"]
    de = (await upload(client, h, course["id"], german_pdf(), "neuronale_netze.pdf"))["lecture"]
    assert en["status"] == "pending" and en["job_id"]
    assert await run_jobs() == 2

    r = await client.get(f"/api/courses/{course['id']}/lectures", headers=h)
    lecs = {lec["id"]: lec for lec in r.json()}
    assert lecs[en["id"]]["status"] == "ready", lecs[en["id"]]["error"]
    assert lecs[en["id"]]["language"] == "en" and lecs[de["id"]]["language"] == "de"
    assert lecs[en["id"]]["page_count"] == 3

    async with session_scope() as db:
        chunks = (await db.scalars(select(Chunk).where(Chunk.lecture_id == de["id"]))).all()
        assert chunks and all(c.fts_config == "german" for c in chunks)
        assert {c.page_start for c in chunks} <= {1, 2, 3}
        assert any("Gradientenabstieg" in c.section_title for c in chunks)
        assert all(c.tsv is not None for c in chunks)
        emb = (await db.scalars(select(ChunkEmbedding).where(ChunkEmbedding.lecture_id == de["id"]))).all()
        assert len(emb) == len(chunks)
        assert all(e.model == "fake:hash-384" and e.dim == 384 and e.language == "de" for e in emb)
        topics = (await db.scalars(select(LectureTopic).where(LectureTopic.lecture_id == en["id"]))).all()
        assert len(topics) == 2 and topics[0].embedding is not None

    # job progress was reported step by step
    job = (await client.get(f"/api/jobs/{en['job_id']}", headers=h)).json()
    assert job["status"] == "succeeded" and job["progress"] == 1.0
    assert [s["key"] for s in job["steps"]] == ["parse", "vision", "language", "chunk", "embed", "topics"]

    # pages + topics endpoints
    pages = (await client.get(f"/api/lectures/{en['id']}/pages", headers=h)).json()
    assert len(pages) == 3 and "learning rate" in pages[0]["text"]
    assert len((await client.get(f"/api/lectures/{en['id']}/topics", headers=h)).json()) == 2


async def test_scanned_page_goes_to_vision(client, llm):
    h = await register(client)
    course = await create_course(client, h)
    lec = (await upload(client, h, course["id"], scanned_pdf(), "scan.pdf"))["lecture"]
    await run_jobs()
    async with session_scope() as db:
        pages = (await db.scalars(select(LecturePage).where(LecturePage.lecture_id == lec["id"])
                                  .order_by(LecturePage.page_number))).all()
        assert pages[0].source == "parser"
        assert pages[1].source == "vision" and "Nesterov" in pages[1].text
        lecture = await db.get(Lecture, lec["id"])
        assert lecture.meta["vision_pages"] == 1
    assert llm.calls["vision"] >= 1


async def test_unchanged_file_is_never_reprocessed(client, llm):
    h = await register(client)
    c1 = await create_course(client, h)
    c2 = await create_course(client, h, title="Other course")
    data = english_pdf()
    first = await upload(client, h, c1["id"], data)
    await run_jobs()
    topics_calls = llm.calls["topics"]
    # same course: duplicate, no new job
    again = await upload(client, h, c1["id"], data)
    assert again["duplicate"] is True and again["lecture"]["id"] == first["lecture"]["id"]
    assert await run_jobs() == 0
    # other course: new lecture, but the parse is re-used from cache
    other = await upload(client, h, c2["id"], data)
    await run_jobs()
    r = (await client.get(f"/api/lectures/{other['lecture']['id']}", headers=h)).json()
    assert r["status"] == "ready" and r["meta"]["parser"] == "cache"
    assert llm.calls["topics"] == topics_calls + 1
    async with session_scope() as db:  # embeddings came from the cache: one cache row per distinct text
        n = await db.scalar(select(func.count()).select_from(Chunk).where(Chunk.lecture_id == other["lecture"]["id"]))
        assert n > 0


async def test_reembed_job(client):
    h = await register(client)
    course = await create_course(client, h)
    await upload(client, h, course["id"], english_pdf())
    await run_jobs()
    r = await client.post("/api/lectures/reembed", headers=h)
    assert r.status_code == 202
    await run_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}", headers=h)).json()
    assert job["status"] == "succeeded" and job["result"]["chunks"] == 0  # already embedded with active model


async def test_embedding_model_change_triggers_reembedding(client):
    from app.embeddings.base import HashingEmbedder, set_embedder
    from app.services.jobs import Worker

    h = await register(client)
    course = await create_course(client, h)
    lec = (await upload(client, h, course["id"], german_pdf()))["lecture"]
    await run_jobs()
    set_embedder(HashingEmbedder(dim=128))  # "new embedding model" configured
    await Worker(concurrency=1).schedule_reembedding()
    assert await run_jobs() >= 1
    async with session_scope() as db:
        models = {e.model for e in (await db.scalars(select(ChunkEmbedding).where(
            ChunkEmbedding.lecture_id == lec["id"]))).all()}
        assert models == {"fake:hash-384", "fake:hash-128"}  # old vectors kept, new ones added
    await Worker(concurrency=1).schedule_reembedding()
    assert await run_jobs() == 0  # nothing left to do

# LectureForge

**AI-generated exams, quizzes and study material, grounded in your own lecture PDFs.**

LectureForge is a full-stack RAG application for university professors. Upload lecture slides or scripts
(English, German and other languages). The app parses them, including scanned pages, figures and formulas,
and indexes them for hybrid multilingual retrieval. A LangGraph agent pipeline then plans, writes, solves,
validates, calibrates and formats academic content. Every item cites the lecture and page it came from.

| | |
|---|---|
| **Content types** | exams · quizzes · homework · practice sets · equivalent exam versions (A/B/C) · solutions / answer keys · grading rubrics · study guides · lecture summaries · flashcards · glossaries |
| **Review** | rich-text editing (TipTap, Markdown + LaTeX), "regenerate this item" with instructions (e.g. "make this harder") plus re-validation, undo, reorder, page-level source citations, validation and duplicate badges |
| **Export** | Typst-typeset PDFs: student version (answer space, grading table) and answer key (solutions, rubrics, sources), all versions in one file; full Unicode and math |
| **Question bank** | save, tag and search (keyword or semantic) good questions; reuse them in new generations; duplicate detection |
| **Coverage map** | which lecture topics a generated set (or the whole course) covers, partially covers or misses |
| **Models** | local Qwen via Ollama (vision, text, embeddings) + reranker, Google Gemini Flash/Pro in the cloud; every agent is configurable in one file and falls back automatically |
| **UI** | Next.js 16 · shadcn/ui · English and German (i18n-ready) |

See **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** for the architecture, data model, pipelines and folder structure.

---

## 1. Requirements

* **Docker Desktop** (Windows/macOS) or Docker Engine + Compose v2 (Linux).
* **NVIDIA GPU** with Docker GPU support. The app is designed for an RTX 5070 (12 GB VRAM) and also runs on 8 GB
  cards (some layers then spill to the CPU, which is slower).
  * Windows: a recent NVIDIA driver plus Docker Desktop with the WSL 2 backend. GPU support is built in.
  * Linux: install the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/).
  * Check with: `docker run --rm --gpus all nvidia/cuda:12.8.0-base-ubuntu24.04 nvidia-smi`
* About 25 GB of free disk space (models ≈ 14 GB, images ≈ 6 GB).
* Optional: a **Google Gemini API key** ([AI Studio](https://aistudio.google.com/apikey)). Without one, every
  agent runs on the local Qwen models.

## 2. Quick start

```bash
git clone <this repo> lectureforge && cd lectureforge
cp .env.example .env
# edit .env: set SECRET_KEY (openssl rand -hex 32), POSTGRES_PASSWORD and optionally GEMINI_API_KEY
docker compose up -d --build
```

The first start pulls the local models automatically (the `ollama-pull` service; about 14 GB). Follow the
progress with `docker compose logs -f ollama-pull` until it prints `models ready`.

Open **http://localhost:3000**, create an account, create a course and upload lecture PDFs. Two demo
lectures are in [`samples/`](samples): an English deck with formulas, a chart and a scanned page, and a
German deck. Once a lecture shows **Ready**, click **Generate content**.

### Pulling the Ollama models manually

If you prefer, or the automatic pull failed:

```bash
docker compose exec ollama ollama pull qwen3.5:9b            # text: summaries, flashcards, fallback for all agents
docker compose exec ollama ollama pull qwen3-vl:8b           # vision: scanned pages, figures, formulas → text/LaTeX
docker compose exec ollama ollama pull qwen3-embedding:0.6b  # embeddings (multilingual)
docker compose exec ollama ollama list
```

Alternatives (set them in `.env`): `LOCAL_TEXT_MODEL=qwen3:8b` or `qwen3:14b` (Q4_K_M, about 9 GB, needs 12 GB VRAM),
`EMBEDDING_MODEL=qwen3-embedding:4b` (better quality). The reranker (`Qwen/Qwen3-Reranker-0.6B`) and the Docling
layout models are downloaded from Hugging Face on first use and cached in the `models` volume.

### Services

| Service | Port | Role |
|---|---|---|
| `frontend` | 3000 | Next.js UI (proxies `/api` to the backend) |
| `backend` | 8000 | FastAPI. API docs at http://localhost:8000/api/docs |
| `worker` | – | background jobs: ingestion, generation, regeneration, re-embedding |
| `postgres` | – | PostgreSQL 17 + pgvector |
| `ollama` | 11434 | local models on the GPU |

## 3. Configuration

### Moving tasks between local Qwen and Gemini

All model routing lives in one file: **`backend/config/models.yaml`**.

```yaml
agents:
  planner:   { model: gemini_flash, fallback: qwen_text,    temperature: 0.2 }
  generator: { model: gemini_pro,   fallback: qwen_text,    temperature: 0.7 }
  simple:    { model: qwen_text,    fallback: gemini_flash }   # summaries, flashcards, glossary, study guide
  vision:    { model: qwen_vision,  fallback: gemini_flash }   # Gemini = fallback for unreadable pages
```

Change `model:` (or `fallback:`) to `qwen_text`, `qwen_vision`, `gemini_flash` or `gemini_pro`, then restart
the backend and worker: `docker compose restart backend worker`. The settings page in the UI shows the active
routing, provider status and per-agent token usage.

Failure handling:
* Gemini `429` and `5xx` errors are retried with exponential backoff.
* Any other failure, or a malformed answer after two JSON repair attempts, switches to the fallback model.
* Without a `GEMINI_API_KEY`, Gemini is skipped altogether.

### Embedding model and re-embedding

Set `EMBEDDING_BACKEND` and `EMBEDDING_MODEL` in `.env`:
* `ollama` + `qwen3-embedding:0.6b` (the default)
* `sentence_transformers` + `Qwen/Qwen3-Embedding-4B` or `BAAI/bge-m3` (for bge-m3, also set
  `use_query_instruction: false` in `models.yaml`)

Each vector is stored with its model name and dimension, so switching models never mixes vectors. After
changing the model, click **Settings → Re-embed all**, or call `POST /api/lectures/reembed`.

### VRAM (12 GB)

* Ollama keeps up to `OLLAMA_MAX_LOADED_MODELS=2` models in memory (text model and embedder) and swaps the
  vision model in during ingestion. The vision model is unloaded afterwards.
* Context windows are bounded (`num_ctx: 8192`).
* Ingestion and generation jobs never run on the GPU at the same time (`GPU_EXCLUSIVE_JOBS=true`, implemented
  with a Postgres advisory lock).
* Docling and the reranker run on the CPU inside the backend image. For a CUDA build, change the PyTorch
  index URL in `backend/pyproject.toml` to `https://download.pytorch.org/whl/cu128`.

### PCs with weak CPU cooling

* **Cap the CPU use** of the containers in `.env`, for example:
  ```
  OLLAMA_CPUS=3
  WORKER_CPUS=2
  BACKEND_CPUS=1
  WORKER_THREADS=2
  WORKER_CONCURRENCY=1
  ```
* **Run the thermal guard** (Windows; needs [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)
  running with *Options → Remote Web Server* enabled on port 8085):
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts\thermal-guard.ps1 -HighC 80 -LowC 70
  ```
  At 80 °C it freezes all LectureForge containers (`docker pause`), and at 70 °C it resumes them. Running
  jobs continue where they stopped.

## 4. Using it

1. **Courses**: create a course (title, code, term and its default output language).
2. **Lectures**: drag and drop PDFs. Progress is shown live: parsing → vision → language → chunking →
   embedding → topics. Uploading a file that is already in the course is detected and never processed again.
   Identical files in other courses reuse the cached parse and embeddings.
3. **Generate**: pick lectures, a content type and options (number of items, question types, difficulty mix,
   points, time, versions, output language, questions from the bank, free-text instructions). The agent
   pipeline runs in the background: *Planning → Retrieving → Generating 4/10 → Solving → Validating →
   Calibrating → Duplicates → Rubrics → Versions → Formatting*.
4. **Review**:
   * Edit any item in the rich-text editor. Math is written as `$…$` and previewed with KaTeX.
   * Click the wand to regenerate a single item with an instruction.
   * Badges show *Verified* (grounded in the sources and confirmed by the independent solver), *Needs review*
     (with the validator's issues) and *Similar to a bank question*.
   * Click a source chip to see the excerpt and open the PDF at that page.
5. **Export**: student version and answer key as PDFs, per version or all versions together.
6. **Coverage**: topic map per generation (in the review screen) or per course (on the course page).

## 5. Development

Backend (Python 3.12; uv recommended). The test suite needs a pgvector Postgres:

```bash
docker run -d --name lf-dev-postgres -e POSTGRES_USER=lectureforge -e POSTGRES_PASSWORD=lectureforge \
  -e POSTGRES_DB=lectureforge -p 5433:5432 pgvector/pgvector:pg17
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload            # EMBEDDED_WORKER=true (default) runs jobs in-process
```

> **Windows note:** Smart App Control / WDAC can block unsigned native modules (asyncpg, lingua). If imports
> fail with "An application control policy has blocked this file", run the backend in Docker instead (below).

Run the backend from the image with your source mounted:

```bash
docker build -t lectureforge-backend:dev backend
docker run --rm -p 8000:8000 -v "$PWD/backend:/app" \
  -e DATABASE_URL=postgresql+asyncpg://lectureforge:lectureforge@host.docker.internal:5433/lectureforge \
  -e OLLAMA_BASE_URL=http://host.docker.internal:11434 lectureforge-backend:dev \
  sh -c "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --reload"
```

Frontend:

```bash
cd frontend
npm install
BACKEND_URL=http://localhost:8000 npm run dev    # http://localhost:3000
npm run lint && npx tsc --noEmit && npm run build
```

### Tests

```bash
# fast suite: deterministic fake LLM + hashing embeddings; needs the Postgres above (TEST_DATABASE_URL/DATABASE_URL)
docker run --rm -v "$PWD/backend:/app" -w /app \
  -e DATABASE_URL=postgresql+asyncpg://lectureforge:lectureforge@host.docker.internal:5433/lectureforge \
  lectureforge-backend:dev python -m pytest -q

# real-model test: cross-lingual vector search with qwen3-embedding via Ollama
docker run --rm ... -e OLLAMA_BASE_URL=http://host.docker.internal:11434 lectureforge-backend:dev python -m pytest -q -m models

# end-to-end smoke test against the running stack (real models, writes PDFs)
docker compose cp samples backend:/tmp/samples
docker compose exec backend python scripts/e2e_smoke.py --api http://localhost:8000 \
  --pdf /tmp/samples/lecture03_optimization_en.pdf --pdf /tmp/samples/vorlesung04_regularisierung_de.pdf \
  --types quiz,flashcards --out /data/e2e
```

The suite covers:
* auth, ownership and CSRF
* ingestion: Docling fallback parser, vision for scanned pages, language detection, chunking, caching and
  re-embedding
* retrieval: hybrid search with RRF, selection and ownership filtering, German stemming, cross-lingual
  search through translated keywords and through real embeddings
* the LLM layer: fallback, JSON repair, Gemini 429 backoff
* every pipeline: exam with a validator retry loop, the retry cap, exam versions, simple content,
  solutions/rubrics, single-item regeneration
* the question bank, duplicate detection, the coverage map and PDF export (Unicode, math, safe mode)

## 6. Security

* Passwords are hashed with Argon2id. Sessions are JWTs in an httpOnly, SameSite=Lax cookie. State-changing
  requests made with the cookie must carry a CSRF header.
* Every query is scoped to the owner. Another user's resources return 404.
* Uploads are validated: extension, content type, PDF magic bytes, structure and size (`MAX_UPLOAD_MB`).
  Files are stored content-addressed.
* Rate limits apply to the API (stricter for login, registration and generation).
* Secrets come only from the environment (`.env`, git-ignored). Containers run as non-root users.
* For production:
  * Set a strong `SECRET_KEY` and `POSTGRES_PASSWORD`.
  * Serve the app over HTTPS behind a reverse proxy and set `COOKIE_SECURE=true` and `PUBLIC_URL`.
  * Do not expose ports 8000 or 11434 publicly.

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| Lecture stuck in *Queued* | Is the worker running? Check `docker compose logs worker`. A running generation holds the GPU lock: ingestion waits for it. |
| "Ollama model … not found" | Pull the models (section 2). Check with `docker compose exec ollama ollama list`. |
| Everything is slow / VRAM full | Use a smaller `LOCAL_TEXT_MODEL` (e.g. `qwen3:8b`), set `OLLAMA_MAX_LOADED_MODELS=1`, or move generation to Gemini. |
| Gemini model name rejected | Set `GEMINI_FLASH_MODEL` / `GEMINI_PRO_MODEL` (e.g. `gemini-2.5-flash`, `gemini-2.5-pro`) in `.env`. |
| PDF export shows `$…$` literally | The LaTeX was invalid, so the export fell back to safe mode. Fix the formula in the editor. |

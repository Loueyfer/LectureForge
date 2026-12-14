# LectureForge — Architecture

## 1. Overview

```
 Browser ──► Next.js 16 (App Router, TS, Tailwind, shadcn/ui, TipTap)  :3000
                │  /api/* rewrite (same origin → httpOnly session cookie)
                ▼
            FastAPI  :8000  ── auth, ownership checks, rate limiting, uploads, CRUD, export
                │  enqueue jobs (rows in `jobs`)
                ▼
            Worker (python -m app.worker) ── claims jobs with FOR UPDATE SKIP LOCKED
                │   ingestion pipeline  /  LangGraph agent pipelines  /  re-embedding
                │   GPU-exclusive jobs hold a Postgres advisory lock
                ├──► Ollama (GPU): Qwen3.5-9B text, Qwen3-VL-8B vision, Qwen3-Embedding-0.6B
                ├──► Google Gemini API: Flash (plan/validate), Pro (generate/solve)
                ├──► Qwen3-Reranker-0.6B (transformers, CPU by default)
                └──► PostgreSQL 17 + pgvector (HNSW on halfvec) + full-text search
```

* **Frontend** — client-rendered dashboard app. TanStack Query for data/polling, a typed i18n layer
  (`src/i18n`, English + German), TipTap editor storing Markdown (+ `$LaTeX$`), KaTeX preview.
* **Backend** — async FastAPI + SQLAlchemy 2 (asyncpg) + Alembic. Every resource query is scoped by `owner_id`;
  foreign resources answer 404 (no ID probing).
* **Jobs** — a Postgres-backed queue (no Redis needed). Progress (`stage`, `%`, per-step status/detail) lives
  on the job row; the UI polls `GET /api/jobs/{id}` (an SSE stream `GET /api/jobs/{id}/events` is also
  available). Crashed jobs are re-queued after 15 min without heartbeat.
* **GPU discipline** — 12 GB VRAM cannot hold all models: Ollama swaps models (`OLLAMA_MAX_LOADED_MODELS=2`),
  context sizes are bounded (`num_ctx` 8192), the vision model is unloaded after ingestion, and ingestion
  and generation jobs never run at the same time (advisory lock `GPU_EXCLUSIVE_JOBS=true`). Torch models in
  the backend image (Docling layout, reranker) run on CPU so the GPU stays with Ollama.

## 2. Model routing (one config file)

`backend/config/models.yaml` defines named models and, per agent, `model` + `fallback`:

| Agent | Default | Fallback | Purpose |
|---|---|---|---|
| planner | Gemini Flash | Qwen text | blueprint (topics, types, difficulty, points, language) |
| generator | Gemini Pro | Qwen text | writes items grounded in cited sources |
| solver | Gemini Pro | Qwen text | solves items independently; compares answers |
| validator | Gemini Flash | Qwen text | grounded / correct / clear verdicts |
| calibrator | Gemini Flash | Qwen text | Bloom level + difficulty classification |
| rubric | Gemini Flash | Qwen text | analytic grading criteria from solutions |
| variants | Gemini Pro | Qwen text | equivalent versions B/C/… |
| duplicate | Qwen text | Gemini Flash | borderline duplicate judgement |
| simple | Qwen text | Gemini Flash | summaries, flashcards, glossary, study guide |
| topics / query_translator | Qwen text | Gemini Flash | lecture topics, cross-lingual keyword queries |
| vision | Qwen3-VL | Gemini Flash | scanned pages, figures, formulas → text/LaTeX |

`LLMRouter` (backend/app/llm/router.py) gives every agent the same API (`text()`, `structured()`):
* providers implement one `LLMClient` interface (`OllamaClient`, `GeminiClient`, `FakeLLMClient` for tests);
* Gemini 429/5xx → exponential backoff with jitter (honours `RetryInfo`); any provider failure → fallback;
  Gemini without API key is skipped up-front;
* structured output: JSON mode + JSON schema (Ollama `format`, Gemini `responseJsonSchema`), Pydantic
  validation, up to 2 repair turns feeding the validation error back, then the fallback model;
* every call is logged to `llm_usage` (agent, provider, model, tokens, latency, success, fallback).

## 3. Data model

```
users(id, email ⓤ, password_hash[argon2id], full_name, institution, locale)
courses(id, owner_id→users, title, code, term, description, language)
lectures(id, owner_id, course_id→courses, title, filename, file_path, file_sha256, file_size, page_count,
         language, language_confidence, status, error, pipeline_version, meta, job_id)   ⓤ(course_id, file_sha256)
lecture_pages(id, lecture_id, page_number, text, source[parser|vision], meta{blocks})
chunks(id, owner_id, course_id, lecture_id, ordinal, page_start, page_end, section_title, heading_path[],
       content, content_hash, language, fts_config, tsv[GIN])
chunk_embeddings(id, chunk_id, lecture_id, course_id, page_start, language, model, dim, embedding vector)
       ⓤ(chunk_id, model); HNSW partial expression index per (model, dim) on embedding::halfvec(dim)
embedding_cache(model, content_hash) → embedding        vision_cache(image_hash, task, model) → text
lecture_topics(id, lecture_id, course_id, ordinal, name, summary, page_start, page_end, embedding, embedding_model)
jobs(id, owner_id, kind, status, progress, stage, message, steps[], payload, result, error, attempts, …)
generations(id, owner_id, course_id, content_type, title, language, prompt, lecture_ids[], options, status,
            job_id, blueprint, report, source_generation_id, error)
generation_items(id, generation_id, position, version[A/B/C], group_key, kind[question|flashcard|section|term],
                 item_type, topic, question(md), options[], answer, solution, points, difficulty, bloom_level,
                 citations[{lecture, page_start, page_end, excerpt, chunk_id}], validation, rubric[], duplicate,
                 status[ok|flagged], history[], extra)
bank_questions(id, owner_id, course_id, item_type, topic, question, options, answer, solution, points,
               difficulty, bloom_level, language, tags[], citations, rubric, times_used, embedding, embedding_model)
llm_usage(id, owner_id, job_id, generation_id, agent, provider, model, prompt_tokens, completion_tokens,
          latency_ms, success, is_fallback, error, created_at)
```

Why a separate `chunk_embeddings` table with an un-dimensioned `vector` column? Several embedding models can
coexist (switching models never breaks search), re-embedding is incremental, and dimensions up to 4000
(Qwen3-Embedding-4B: 2560) are indexable through `halfvec` HNSW partial indexes.

## 4. Ingestion pipeline (`app/ingestion`)

1. **Validate** (API): `.pdf` + content type + `%PDF-` magic + `%%EOF` + opens with pdfium + size cap; stored
   content-addressed (`uploads/<owner>/<course>/<sha256>.pdf`). Same file in the same course → returned as
   duplicate, never processed again.
2. **Parse** with Docling (layout, reading order, headings, tables → Markdown; OCR off). Fallback: pypdfium2.
   If an identical file was processed before, pages are copied from that result (cache).
3. **Vision** only where needed: pages under 200 chars (scanned), figures ≥ 140 px, garbled formula regions →
   Qwen-VL (`[Figure: …]` descriptions, LaTeX for maths); unreadable output → Gemini fallback. Cached by image hash.
4. **Language** per page (lingua) → majority by text length; per-chunk language for mixed decks.
5. **Chunk** by section/heading (tiny slides merged, long sections split at sentence boundaries, overlap),
   keeping page ranges, section titles and heading paths.
6. **Embed** locally (Ollama `qwen3-embedding:0.6b`, or sentence-transformers Qwen3-Embedding-4B / bge-m3),
   cached by content hash; stored with model name and dimension; HNSW index ensured.
7. **Topics** (local Qwen) with page ranges → used by the planner and the coverage map.

`POST /api/lectures/reembed` (or a model change) re-embeds everything missing for the active model.

## 5. Retrieval (`app/retrieval/hybrid.py`)

Only the selected lectures of the requesting owner are searched.
* Vector: cosine on `embedding::halfvec(dim)` (HNSW, iterative scan) — multilingual model ⇒ cross-lingual.
* Keyword: Postgres FTS per chunk language config (`german`, `english`, …); the query is OR-ed lexemes and is
  also **translated into each lecture language** by the local LLM (cached) so English prompts match German text.
* Reciprocal Rank Fusion (k=60) → top 30 → local reranker (Qwen3-Reranker yes/no logits or bge CrossEncoder)
  → best chunks with lecture/page metadata for citations.

## 6. Agent pipelines (LangGraph, `app/agents`)

```
assessment:  plan → retrieve → generate → solve → validate ─(failed & retries<2)→ generate
                                                   └→ calibrate ─(rebalance ≤1 round)→ generate
                                                          └→ dedup → rubric → variants → format
simple:      prepare (lecture windows / topic retrieval) → generate (local Qwen) → format
solutions:   problems → retrieve → solve (worked solutions) → validate ─(retry)→ solve → rubric → format
regenerate:  retrieve (+ originally cited chunks) → generator(+instruction) → solve → validate (1 retry) → rubric
```

* Sources are given short IDs `[S1]…`; items cite them and are mapped back to lecture + pages.
* Closed items are checked deterministically (option sets), numerical by tolerance, free-form by an LLM
  equivalence check. Validator verdicts + solver disagreement decide; failures go back to the generator with
  the issues; after the cap the item is kept but **flagged** for review (never silently dropped).
* Calibrator re-labels difficulty/Bloom honestly and, if the mix deviates >20 %, rewrites up to a third of the
  items once (the previous accepted version is restored if a rewrite fails validation).
* Duplicate detector: embedding similarity vs. the question bank and within the set; 0.82–0.92 judged by Qwen.
* Progress is reported per node ("Generating 4/10…") to the job row.

## 7. Export (`app/export`)

Typst (via `typst` Python bindings) with vendored `cmarker` (Markdown) + `mitex` (LaTeX → Typst math);
Noto fonts in the image give full Unicode (Latin, Greek, Cyrillic, CJK, Arabic, Devanagari). Student version
(answer space, grading table, name/ID fields) and answer key (correct options, solutions, rubric tables,
citations); all versions A/B/C in one PDF or separately. Broken LaTeX falls back to a safe mode instead of failing.

## 8. Security

Argon2id password hashing (auto-rehash), JWT in an httpOnly SameSite=Lax cookie (Bearer also accepted),
CSRF header required for cookie-authenticated state changes, owner checks on every resource, upload type/size/
structure validation, rate limiting (slowapi; stricter on auth and generation), secrets only from environment,
security headers, non-root containers, Markdown rendered without raw HTML (frontend) and without raw Typst (PDF).

## 9. Folder structure

```
lectureforge/
├─ docker-compose.yml · .env.example · README.md · docs/ARCHITECTURE.md · samples/ (demo lecture PDFs)
├─ backend/
│  ├─ Dockerfile · pyproject.toml · uv.lock · alembic.ini · alembic/versions/0001_initial_schema.py
│  ├─ config/models.yaml                ← model routing for every agent
│  ├─ scripts/make_sample_lectures.py
│  ├─ app/
│  │  ├─ main.py · worker.py
│  │  ├─ core/ (config, security, ratelimit)      db/ (base, session)      models/ · schemas/
│  │  ├─ api/ (deps, routes: auth, courses, lectures, jobs, generations, bank, system)
│  │  ├─ llm/ (base, config, ollama, gemini, fake, router)
│  │  ├─ ingestion/ (parser, vision, language, chunker, topics, pipeline)
│  │  ├─ embeddings/ (backends, cache + vector indexes)      retrieval/ (hybrid, rerank)
│  │  ├─ agents/ (core, prompts, schemas, assessment, simple, solutions, runner)
│  │  ├─ services/ (jobs, storage, persist, dedup, coverage, registry)
│  │  └─ export/ (typst_export, templates/main.typ, typst_packages/ vendored cmarker+mitex)
│  └─ tests/ (auth, ingestion, retrieval incl. cross-lingual, agents, review/export; fake LLM; PDF builders)
└─ frontend/
   ├─ Dockerfile · next.config.ts
   └─ src/
      ├─ app/ (auth)/login|register · (app)/dashboard|courses|courses/[id]|courses/[id]/generate|
      │        generations/[id]|bank|settings
      ├─ components/ (app-shell, rich-editor, markdown, coverage-map, job-progress, bank-picker,
      │               course/*, generation/*, ui/* shadcn)
      ├─ i18n/ (en.ts, de.ts, provider.tsx)
      └─ lib/ (api.ts, queries.ts, types.ts)
```

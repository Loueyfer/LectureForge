"""Embedding backends: Ollama (default, qwen3-embedding), sentence-transformers (Qwen3-Embedding / bge-m3),
and a deterministic hashing embedder for tests."""

from __future__ import annotations

import abc
import asyncio
import hashlib
import logging
import math
import re
import threading
import unicodedata

import httpx

from app.llm.config import EmbeddingsConfig, get_models_config

log = logging.getLogger(__name__)


def l2_normalize(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def to_pgvector(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Embedder(abc.ABC):
    model_name: str  # stable identifier stored next to every vector

    @abc.abstractmethod
    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    @abc.abstractmethod
    async def embed_query(self, text: str) -> list[float]: ...


class OllamaEmbedder(Embedder):
    def __init__(self, cfg: EmbeddingsConfig, base_url: str, keep_alive: str = "5m"):
        self.cfg = cfg
        self.model_name = f"ollama:{cfg.model}"
        self._client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=600)
        self.keep_alive = keep_alive

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.cfg.batch_size):
            batch = texts[i : i + self.cfg.batch_size]
            r = None
            for attempt in range(6):  # Ollama may still be starting (e.g. after a reboot)
                try:
                    r = await self._client.post(
                        "/api/embed",
                        json={"model": self.cfg.model, "input": batch, "truncate": True, "keep_alive": self.keep_alive},
                    )
                    break
                except httpx.TransportError as e:
                    if attempt == 5:
                        raise RuntimeError(f"Ollama embeddings unreachable: {e}") from e
                    await asyncio.sleep(min(30, 2 ** (attempt + 1)))
            if r.status_code >= 400:
                raise RuntimeError(f"Ollama embed error {r.status_code}: {r.text[:300]}")
            out.extend(l2_normalize(v) for v in r.json()["embeddings"])
        return out

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self._embed(texts)

    async def embed_query(self, text: str) -> list[float]:
        if self.cfg.use_query_instruction and self.cfg.query_instruction:
            text = f"Instruct: {self.cfg.query_instruction}\nQuery: {text}"
        return (await self._embed([text]))[0]


def _device(pref: str) -> str:
    if pref != "auto":
        return pref
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:  # noqa: BLE001
        return "cpu"


class SentenceTransformerEmbedder(Embedder):
    _lock = threading.Lock()

    def __init__(self, cfg: EmbeddingsConfig):
        self.cfg = cfg
        self.model_name = f"st:{cfg.model}"
        self._model = None

    def _load(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            log.info("loading embedding model %s", self.cfg.model)
            self._model = SentenceTransformer(self.cfg.model, device=_device(self.cfg.device))
        return self._model

    def _encode(self, texts: list[str], query: bool) -> list[list[float]]:
        with self._lock:
            model = self._load()
            kwargs = {}
            if query and self.cfg.use_query_instruction and self.cfg.query_instruction:
                kwargs["prompt"] = f"Instruct: {self.cfg.query_instruction}\nQuery: "
            vecs = model.encode(texts, batch_size=self.cfg.batch_size, normalize_embeddings=True, **kwargs)
            return [v.tolist() for v in vecs]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self._encode, texts, False)

    async def embed_query(self, text: str) -> list[float]:
        return (await asyncio.to_thread(self._encode, [text], True))[0]


_TOKEN = re.compile(r"\w+", re.U)


class HashingEmbedder(Embedder):
    """Bag of words + char trigrams hashed into a fixed space. Deterministic, model-free (tests)."""

    def __init__(self, dim: int = 384):
        self.dim = dim
        self.model_name = f"fake:hash-{dim}"

    def _vec(self, text: str) -> list[float]:
        text = unicodedata.normalize("NFKD", text.lower())
        v = [0.0] * self.dim
        for tok in _TOKEN.findall(text):
            feats = [tok] + [tok[i : i + 4] for i in range(max(1, len(tok) - 3))]
            for j, f in enumerate(feats):
                h = int(hashlib.md5(f.encode()).hexdigest(), 16)
                v[h % self.dim] += (1.0 if j == 0 else 0.5) * (1 if (h >> 8) & 1 else -1)
        return l2_normalize(v)

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


_embedder: Embedder | None = None


def build_embedder(cfg: EmbeddingsConfig | None = None) -> Embedder:
    mc = get_models_config()
    cfg = cfg or mc.embeddings
    if cfg.backend == "ollama":
        return OllamaEmbedder(cfg, mc.providers.ollama.base_url, mc.providers.ollama.keep_alive)
    if cfg.backend == "sentence_transformers":
        return SentenceTransformerEmbedder(cfg)
    return HashingEmbedder()


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        _embedder = build_embedder()
    return _embedder


def set_embedder(e: Embedder | None) -> None:
    global _embedder
    _embedder = e


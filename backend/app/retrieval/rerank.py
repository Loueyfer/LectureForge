"""Local rerankers: Qwen3-Reranker (causal-LM yes/no scoring) or a CrossEncoder (bge-reranker-v2-m3)."""

from __future__ import annotations

import abc
import asyncio
import logging
import threading

from app.llm.config import RerankerConfig, get_models_config

log = logging.getLogger(__name__)


class Reranker(abc.ABC):
    @abc.abstractmethod
    async def scores(self, query: str, docs: list[str]) -> list[float]: ...


class NoopReranker(Reranker):
    async def scores(self, query: str, docs: list[str]) -> list[float]:
        return [1.0 / (i + 1) for i in range(len(docs))]  # keep fused order


def _device(pref: str) -> str:
    if pref != "auto":
        return pref
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:  # noqa: BLE001
        return "cpu"


class Qwen3Reranker(Reranker):
    _lock = threading.Lock()

    def __init__(self, cfg: RerankerConfig):
        self.cfg = cfg
        self._model = None
        self._tok = None

    def _load(self):
        if self._model is None:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            log.info("loading reranker %s", self.cfg.model)
            dev = _device(self.cfg.device)
            self._tok = AutoTokenizer.from_pretrained(self.cfg.model, padding_side="left")
            dtype = torch.float16 if dev == "cuda" else torch.float32
            self._model = AutoModelForCausalLM.from_pretrained(self.cfg.model, dtype=dtype).to(dev).eval()
            self._yes = self._tok.convert_tokens_to_ids("yes")
            self._no = self._tok.convert_tokens_to_ids("no")
            self._prefix = self._tok.encode(
                "<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the "
                "Instruct provided. Note that the answer can only be \"yes\" or \"no\".<|im_end|>\n<|im_start|>user\n",
                add_special_tokens=False)
            self._suffix = self._tok.encode("<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n",
                                            add_special_tokens=False)
            self._dev = dev
        return self._model

    def _score_sync(self, query: str, docs: list[str]) -> list[float]:
        import torch

        with self._lock:
            model = self._load()
            out: list[float] = []
            max_body = self.cfg.max_length - len(self._prefix) - len(self._suffix)
            for i in range(0, len(docs), self.cfg.batch_size):
                pairs = [f"<Instruct>: {self.cfg.instruction}\n<Query>: {query}\n<Document>: {d}"
                         for d in docs[i : i + self.cfg.batch_size]]
                enc = self._tok(pairs, padding=False, truncation="longest_first", return_attention_mask=False,
                                max_length=max_body)
                ids = [self._prefix + x + self._suffix for x in enc["input_ids"]]
                batch = self._tok.pad({"input_ids": ids}, padding=True, return_tensors="pt").to(self._dev)
                with torch.no_grad():
                    logits = model(**batch).logits[:, -1, :]
                    pair = torch.stack([logits[:, self._no], logits[:, self._yes]], dim=1)
                    probs = torch.nn.functional.log_softmax(pair.float(), dim=1)[:, 1].exp()
                out.extend(probs.tolist())
            return out

    async def scores(self, query: str, docs: list[str]) -> list[float]:
        return await asyncio.to_thread(self._score_sync, query, docs)


class CrossEncoderReranker(Reranker):
    _lock = threading.Lock()

    def __init__(self, cfg: RerankerConfig):
        self.cfg = cfg
        self._model = None

    def _score_sync(self, query: str, docs: list[str]) -> list[float]:
        with self._lock:
            if self._model is None:
                from sentence_transformers import CrossEncoder

                self._model = CrossEncoder(self.cfg.model, max_length=self.cfg.max_length,
                                           device=_device(self.cfg.device))
            return [float(s) for s in self._model.predict([(query, d) for d in docs],
                                                          batch_size=self.cfg.batch_size)]

    async def scores(self, query: str, docs: list[str]) -> list[float]:
        return await asyncio.to_thread(self._score_sync, query, docs)


class SafeReranker(Reranker):
    """Never let a reranker failure (e.g. model download offline) break retrieval."""

    def __init__(self, inner: Reranker):
        self.inner = inner
        self.disabled = False

    async def scores(self, query: str, docs: list[str]) -> list[float]:
        if not self.disabled:
            try:
                return await self.inner.scores(query, docs)
            except Exception as e:  # noqa: BLE001
                log.error("reranker failed, falling back to fused ranking: %s", e)
                self.disabled = True
        return await NoopReranker().scores(query, docs)


_reranker: Reranker | None = None


def get_reranker() -> Reranker:
    global _reranker
    if _reranker is None:
        cfg = get_models_config().reranker
        inner: Reranker
        if cfg.backend == "qwen3":
            inner = Qwen3Reranker(cfg)
        elif cfg.backend == "cross_encoder":
            inner = CrossEncoderReranker(cfg)
        else:
            inner = NoopReranker()
        _reranker = SafeReranker(inner)
    return _reranker


def set_reranker(r: Reranker | None) -> None:
    global _reranker
    _reranker = r

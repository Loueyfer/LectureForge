"""Ollama provider (local Qwen models). Ollama swaps models in/out of VRAM on demand."""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from typing import Any

import httpx

from app.llm.base import LLMClient, LLMError, LLMResponse, Message, ProviderUnavailable
from app.llm.config import ModelSpec, OllamaProviderConfig

log = logging.getLogger(__name__)


class OllamaClient(LLMClient):
    name = "ollama"

    def __init__(self, cfg: OllamaProviderConfig):
        self.cfg = cfg
        self._client = httpx.AsyncClient(base_url=cfg.base_url.rstrip("/"), timeout=cfg.timeout_s)
        self._sem = asyncio.Semaphore(max(1, cfg.max_concurrency))
        self._no_think_support: set[str] = set()

    async def complete(
        self,
        spec: ModelSpec,
        messages: list[Message],
        *,
        temperature: float = 0.3,
        max_tokens: int = 4096,
        json_schema: dict[str, Any] | None = None,
        agent: str = "",
    ) -> LLMResponse:
        body: dict[str, Any] = {
            "model": spec.model,
            "stream": False,
            "keep_alive": self.cfg.keep_alive,
            "messages": [self._msg(m) for m in messages],
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        if spec.num_ctx:
            body["options"]["num_ctx"] = spec.num_ctx
        if json_schema is not None:
            body["format"] = json_schema
        if spec.think is not None and spec.model not in self._no_think_support:
            body["think"] = spec.think

        async with self._sem:
            t0 = time.perf_counter()
            for attempt in range(5):  # retry connection errors: Ollama may still be starting
                try:
                    r = await self._client.post("/api/chat", json=body)
                    break
                except httpx.ConnectError as e:
                    if attempt == 4:
                        raise ProviderUnavailable(f"Ollama unreachable at {self.cfg.base_url}: {e}") from e
                    await asyncio.sleep(min(20, 2 ** (attempt + 1)))
                except httpx.HTTPError as e:
                    raise ProviderUnavailable(f"Ollama unreachable at {self.cfg.base_url}: {e}") from e
            if r.status_code == 400 and "think" in r.text.lower() and "think" in body:
                self._no_think_support.add(spec.model)
                body.pop("think", None)
                r = await self._client.post("/api/chat", json=body)
            latency = int((time.perf_counter() - t0) * 1000)

        if r.status_code == 404:
            raise ProviderUnavailable(f"Ollama model '{spec.model}' not found. Run: ollama pull {spec.model}")
        if r.status_code >= 400:
            raise LLMError(f"Ollama error {r.status_code}: {r.text[:500]}", status=r.status_code,
                           retryable=r.status_code >= 500)
        data = r.json()
        msg = data.get("message") or {}
        return LLMResponse(
            text=msg.get("content", "") or "",
            provider=self.name,
            model=spec.model,
            prompt_tokens=int(data.get("prompt_eval_count") or 0),
            completion_tokens=int(data.get("eval_count") or 0),
            latency_ms=latency,
            finish_reason=data.get("done_reason"),
        )

    @staticmethod
    def _msg(m: Message) -> dict[str, Any]:
        out: dict[str, Any] = {"role": m.role, "content": m.content}
        if m.images:
            out["images"] = [base64.b64encode(i.data).decode() for i in m.images]
        return out

    async def unload(self, model: str) -> None:
        """Free VRAM (used between ingestion and generation phases)."""
        try:
            await self._client.post("/api/generate", json={"model": model, "keep_alive": 0})
        except httpx.HTTPError:
            log.debug("could not unload %s", model)

    async def list_models(self) -> list[str]:
        r = await self._client.get("/api/tags")
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]

    async def aclose(self) -> None:
        await self._client.aclose()

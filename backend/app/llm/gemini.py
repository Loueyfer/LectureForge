"""Google Gemini provider via the REST API (one API key from the environment).

Retries 429 / 5xx with exponential backoff + jitter (honouring the server's RetryInfo when present).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import random
import re
import time
from typing import Any

import httpx

from app.llm.base import LLMClient, LLMError, LLMResponse, Message, ProviderUnavailable, RateLimitError
from app.llm.config import GeminiProviderConfig, ModelSpec

log = logging.getLogger(__name__)


class GeminiClient(LLMClient):
    name = "gemini"

    def __init__(self, cfg: GeminiProviderConfig, api_key: str | None = None):
        self.cfg = cfg
        self.api_key = api_key or os.environ.get(cfg.api_key_env)
        self._client = httpx.AsyncClient(base_url=cfg.base_url.rstrip("/"), timeout=cfg.timeout_s)
        self._sem = asyncio.Semaphore(max(1, cfg.max_concurrency))
        self._native_schema = cfg.native_json_schema

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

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
        if not self.api_key:
            raise ProviderUnavailable(f"{self.cfg.api_key_env} is not set")

        system = "\n\n".join(m.content for m in messages if m.role == "system")
        contents = []
        for m in messages:
            if m.role == "system":
                continue
            parts: list[dict[str, Any]] = [{"text": m.content}] if m.content else []
            for img in m.images:
                parts.append({"inline_data": {"mime_type": img.mime, "data": base64.b64encode(img.data).decode()}})
            contents.append({"role": "model" if m.role == "assistant" else "user", "parts": parts or [{"text": ""}]})

        gen_cfg: dict[str, Any] = {"temperature": temperature, "maxOutputTokens": max_tokens}
        if json_schema is not None:
            gen_cfg["responseMimeType"] = "application/json"
            if self._native_schema:
                gen_cfg["responseJsonSchema"] = json_schema
        body: dict[str, Any] = {"contents": contents, "generationConfig": gen_cfg}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}

        attempt = 0
        while True:
            attempt += 1
            try:
                return await self._post(spec, body)
            except RateLimitError as e:
                if attempt > self.cfg.max_retries:
                    raise
                delay = e.retry_after or min(self.cfg.backoff_max_s, self.cfg.backoff_base_s * 2 ** (attempt - 1))
                delay *= 1 + random.uniform(0, 0.25)
                log.warning("Gemini 429 (%s), retry %d/%d in %.1fs", agent, attempt, self.cfg.max_retries, delay)
                await asyncio.sleep(delay)
            except LLMError as e:
                if e.status == 400 and "responseJsonSchema" in gen_cfg and "schema" in str(e).lower():
                    log.warning("Gemini rejected native JSON schema; falling back to prompt-only schema")
                    self._native_schema = False
                    gen_cfg.pop("responseJsonSchema", None)
                    continue
                if e.retryable and attempt <= self.cfg.max_retries:
                    delay = min(self.cfg.backoff_max_s, self.cfg.backoff_base_s * 2 ** (attempt - 1))
                    await asyncio.sleep(delay * (1 + random.uniform(0, 0.25)))
                    continue
                raise

    async def _post(self, spec: ModelSpec, body: dict[str, Any]) -> LLMResponse:
        async with self._sem:
            t0 = time.perf_counter()
            try:
                r = await self._client.post(
                    f"/models/{spec.model}:generateContent",
                    json=body,
                    headers={"x-goog-api-key": self.api_key or ""},
                )
            except httpx.TimeoutException as e:
                raise LLMError(f"Gemini timeout: {e}", retryable=True) from e
            except httpx.HTTPError as e:
                raise ProviderUnavailable(f"Gemini unreachable: {e}") from e
            latency = int((time.perf_counter() - t0) * 1000)

        if r.status_code == 429:
            raise RateLimitError(f"Gemini rate limited: {r.text[:300]}", retry_after=_retry_delay(r))
        if r.status_code >= 400:
            raise LLMError(f"Gemini error {r.status_code}: {r.text[:600]}", status=r.status_code,
                           retryable=r.status_code >= 500)
        data = r.json()
        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
            raise LLMError(f"Gemini returned no output ({reason})")
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        usage = data.get("usageMetadata") or {}
        return LLMResponse(
            text=text,
            provider=self.name,
            model=spec.model,
            prompt_tokens=int(usage.get("promptTokenCount") or 0),
            completion_tokens=int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0),
            latency_ms=latency,
            finish_reason=cands[0].get("finishReason"),
        )

    async def list_models(self) -> list[str]:
        if not self.api_key:
            return []
        r = await self._client.get("/models", headers={"x-goog-api-key": self.api_key}, params={"pageSize": 200})
        r.raise_for_status()
        return [m["name"].removeprefix("models/") for m in r.json().get("models", [])]

    async def aclose(self) -> None:
        await self._client.aclose()


def _retry_delay(r: httpx.Response) -> float | None:
    if ra := r.headers.get("retry-after"):
        try:
            return float(ra)
        except ValueError:
            pass
    try:
        for d in r.json().get("error", {}).get("details", []):
            if "retryDelay" in d:
                m = re.match(r"([\d.]+)s", d["retryDelay"])
                if m:
                    return float(m.group(1))
    except Exception:  # noqa: BLE001
        return None
    return None

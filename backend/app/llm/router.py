"""Per-agent model routing with automatic fallback, structured JSON output and usage logging.

    router = get_router()
    plan = await router.structured("planner", messages, Blueprint)
    text = await router.text("simple", messages)

Fallback order: the agent's `model` then its `fallback` (Gemini -> local Qwen or local -> Gemini).
Structured output: JSON mode (+ native schema when supported), Pydantic validation, and up to
`repair_attempts` repair-and-retry turns feeding the validation error back to the model.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from app.llm.base import (
    LLMClient,
    LLMError,
    LLMResponse,
    Message,
    ProviderUnavailable,
    StructuredOutputError,
    call_context,
    inline_json_schema,
)
from app.llm.config import ModelsConfig, ModelSpec, get_models_config

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class UsageSink:
    """Writes one llm_usage row per provider call. Failures never break generation."""

    async def record(self, **kw: Any) -> None:
        from app.db.session import session_scope
        from app.models import LLMUsage

        ctx = call_context.get()
        try:
            async with session_scope() as db:
                db.add(LLMUsage(owner_id=ctx.owner_id, job_id=ctx.job_id, generation_id=ctx.generation_id, **kw))
        except Exception as e:  # noqa: BLE001
            log.debug("usage logging failed: %s", e)


class LLMRouter:
    def __init__(self, config: ModelsConfig, clients: dict[str, LLMClient], usage: UsageSink | None = None,
                 repair_attempts: int = 2):
        self.config = config
        self.clients = clients
        self.usage = usage or UsageSink()
        self.repair_attempts = repair_attempts

    # ------------------------------------------------------------------ public API
    def chain(self, agent: str) -> list[tuple[str, ModelSpec]]:
        route = self.config.route(agent)
        names = [route.model] + ([route.fallback] if route.fallback and route.fallback != route.model else [])
        chain = [(n, self.config.models[n]) for n in names]
        # skip providers that cannot work at all (e.g. Gemini without API key) so we go straight to the fallback
        usable = [(n, s) for n, s in chain if getattr(self.clients.get(s.provider), "configured", True)]
        return usable or chain

    def primary_provider(self, agent: str) -> str:
        return self.chain(agent)[0][1].provider

    def describe(self, agent: str) -> str:
        return " → ".join(f"{s.provider}:{s.model}" for _, s in self.chain(agent))

    async def text(self, agent: str, messages: list[Message], *, temperature: float | None = None,
                   max_tokens: int | None = None, accept: Callable[[str], bool] | None = None) -> LLMResponse:
        """Free-text completion. `accept` is an optional quality check; a rejected answer moves on to the
        fallback model (e.g. local vision model could not read a page -> Gemini)."""
        route = self.config.route(agent)
        errors: list[str] = []
        for i, (_, spec) in enumerate(self.chain(agent)):
            try:
                resp = await self._call(agent, spec, messages, temperature=route.temperature if temperature is None else temperature,
                                        max_tokens=max_tokens or route.max_tokens, json_schema=None, is_fallback=i > 0)
                if resp.text.strip() and (accept is None or accept(resp.text)):
                    return resp
                errors.append(f"{spec.provider}:{spec.model}: empty or rejected response")
            except LLMError as e:
                errors.append(f"{spec.provider}:{spec.model}: {e}")
                log.warning("agent %s: %s failed (%s), trying fallback", agent, spec.model, e)
        raise LLMError(f"All models failed for agent '{agent}': " + " | ".join(errors))

    async def structured(self, agent: str, messages: list[Message], schema: type[T], *,
                         temperature: float | None = None, max_tokens: int | None = None) -> T:
        route = self.config.route(agent)
        json_schema = inline_json_schema(schema.model_json_schema())
        schema_hint = (
            "\n\nReturn ONLY a single JSON object (no markdown fences, no commentary) that validates against "
            f"this JSON Schema:\n{json.dumps(json_schema, ensure_ascii=False)}"
        )
        base_msgs = _with_schema_hint(messages, schema_hint)
        errors: list[str] = []
        for i, (_, spec) in enumerate(self.chain(agent)):
            msgs = list(base_msgs)
            try:
                for attempt in range(self.repair_attempts + 1):
                    resp = await self._call(
                        agent, spec, msgs,
                        temperature=route.temperature if temperature is None else temperature,
                        max_tokens=max_tokens or route.max_tokens, json_schema=json_schema, is_fallback=i > 0,
                    )
                    try:
                        return parse_structured(resp.text, schema)
                    except (ValidationError, ValueError) as e:
                        err = _short_error(e)
                        log.info("agent %s: invalid JSON from %s (attempt %d): %s", agent, spec.model, attempt + 1, err)
                        if attempt >= self.repair_attempts:
                            raise StructuredOutputError(f"invalid JSON after {attempt + 1} attempts: {err}") from e
                        msgs = msgs + [
                            Message("assistant", resp.text[:12000]),
                            Message("user", "Your previous answer was not valid for the required JSON schema.\n"
                                            f"Problems: {err}\nReturn the corrected, complete JSON object only."),
                        ]
            except LLMError as e:
                errors.append(f"{spec.provider}:{spec.model}: {e}")
                log.warning("agent %s: %s failed (%s)%s", agent, spec.model, e,
                            "; trying fallback" if i == 0 and len(self.chain(agent)) > 1 else "")
        raise StructuredOutputError(f"All models failed for agent '{agent}': " + " | ".join(errors))

    # ------------------------------------------------------------------ internals
    async def _call(self, agent: str, spec: ModelSpec, messages: list[Message], *, temperature: float,
                    max_tokens: int, json_schema: dict[str, Any] | None, is_fallback: bool) -> LLMResponse:
        client = self.clients.get(spec.provider)
        if client is None:
            raise ProviderUnavailable(f"provider '{spec.provider}' not configured")
        t0 = time.perf_counter()
        try:
            resp = await client.complete(spec, messages, temperature=temperature, max_tokens=max_tokens,
                                         json_schema=json_schema, agent=agent)
        except LLMError as e:
            if not isinstance(e, ProviderUnavailable) or "not set" not in str(e):
                await self.usage.record(agent=agent, provider=spec.provider, model=spec.model, success=False,
                                        is_fallback=is_fallback, error=str(e)[:1000],
                                        latency_ms=int((time.perf_counter() - t0) * 1000))
            raise
        await self.usage.record(agent=agent, provider=spec.provider, model=spec.model, success=True,
                                is_fallback=is_fallback, prompt_tokens=resp.prompt_tokens,
                                completion_tokens=resp.completion_tokens, latency_ms=resp.latency_ms)
        return resp

    async def aclose(self) -> None:
        for c in self.clients.values():
            await c.aclose()


def _with_schema_hint(messages: list[Message], hint: str) -> list[Message]:
    msgs = list(messages)
    for idx, m in enumerate(msgs):
        if m.role == "system":
            msgs[idx] = Message("system", m.content + hint, m.images)
            return msgs
    return [Message("system", hint.strip())] + msgs


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def extract_json(text: str) -> Any:
    text = text.strip()
    # strip reasoning blocks some local models emit
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    if m := _FENCE.search(text):
        text = m.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise ValueError("no JSON object found in model output")
    depth, in_str, esc = 0, False, False
    opener = text[start]
    closer = "}" if opener == "{" else "]"
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return json.loads(text[start : i + 1])
    raise ValueError("unterminated JSON in model output (output may have been truncated)")


def parse_structured(text: str, schema: type[T]) -> T:
    data = extract_json(text)
    if isinstance(data, list):
        # tolerate a bare list when the schema has exactly one list field
        list_fields = [n for n, f in schema.model_fields.items() if "list" in str(f.annotation).lower()]
        if len(list_fields) == 1:
            data = {list_fields[0]: data}
    return schema.model_validate(data)


def _short_error(e: Exception) -> str:
    if isinstance(e, ValidationError):
        return "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()[:8]
        )
    return str(e)[:500]


# ---------------------------------------------------------------------- singleton
_router: LLMRouter | None = None


def build_router(config: ModelsConfig | None = None) -> LLMRouter:
    from app.core.config import get_settings
    from app.llm.gemini import GeminiClient
    from app.llm.ollama import OllamaClient

    config = config or get_models_config()
    clients: dict[str, LLMClient] = {
        "ollama": OllamaClient(config.providers.ollama),
        "gemini": GeminiClient(config.providers.gemini, api_key=get_settings().gemini_api_key),
    }
    return LLMRouter(config, clients)


def get_router() -> LLMRouter:
    global _router
    if _router is None:
        _router = build_router()
    return _router


def set_router(router: LLMRouter | None) -> None:
    """Test hook / hot reload."""
    global _router
    _router = router

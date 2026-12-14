"""Provider-agnostic LLM interface. Every provider implements LLMClient.complete()."""

from __future__ import annotations

import abc
import contextvars
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from app.llm.config import ModelSpec


@dataclass(slots=True)
class ImageInput:
    data: bytes
    mime: str = "image/png"


@dataclass(slots=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: str
    images: list[ImageInput] = field(default_factory=list)


@dataclass(slots=True)
class LLMResponse:
    text: str
    provider: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    finish_reason: str | None = None


class LLMError(Exception):
    """Base error. `retryable` errors are retried by the provider itself; others trigger fallback."""

    def __init__(self, message: str, *, retryable: bool = False, status: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status = status


class RateLimitError(LLMError):
    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message, retryable=True, status=429)
        self.retry_after = retry_after


class ProviderUnavailable(LLMError):
    """Provider not configured (e.g. no API key) or unreachable."""


class StructuredOutputError(LLMError):
    pass


@dataclass(slots=True)
class CallContext:
    """Attribution for usage logging, set per job via contextvars."""

    owner_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None
    generation_id: uuid.UUID | None = None


call_context: contextvars.ContextVar[CallContext] = contextvars.ContextVar("llm_call_context", default=CallContext())


class LLMClient(abc.ABC):
    """One interface, several providers (Ollama, Gemini, fake for tests)."""

    name: str

    @abc.abstractmethod
    async def complete(
        self,
        spec: ModelSpec,
        messages: list[Message],
        *,
        temperature: float = 0.3,
        max_tokens: int = 4096,
        json_schema: dict[str, Any] | None = None,
        agent: str = "",
    ) -> LLMResponse: ...

    async def aclose(self) -> None:  # pragma: no cover - default no-op
        return None


def inline_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Resolve $ref/$defs and drop metadata keys most structured-output backends dislike.

    Metadata keys (title, default, examples) are only dropped on schema nodes, never inside a `properties`
    mapping, where they are field names (e.g. a model field called `title`)."""
    defs = schema.get("$defs", {}) or schema.get("definitions", {})
    drop = {"$defs", "definitions", "title", "default", "examples"}

    def resolve(node: Any, depth: int = 0, field_map: bool = False) -> Any:
        if depth > 40:
            return {}
        if isinstance(node, dict):
            if not field_map and "$ref" in node:
                name = node["$ref"].split("/")[-1]
                target = dict(defs.get(name, {}))
                target.update({k: v for k, v in node.items() if k != "$ref"})
                return resolve(target, depth + 1)
            out = {}
            for k, v in node.items():
                if field_map:  # k is a field name, v is its schema
                    out[k] = resolve(v, depth + 1)
                elif k in drop:
                    continue
                else:
                    out[k] = resolve(v, depth + 1, field_map=(k == "properties"))
            return out
        if isinstance(node, list):
            return [resolve(x, depth + 1) for x in node]
        return node

    return resolve(schema)

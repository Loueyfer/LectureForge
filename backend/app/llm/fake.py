"""Deterministic in-process LLM used by the test-suite (provider: fake)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from app.llm.base import LLMClient, LLMResponse, Message
from app.llm.config import ModelSpec

Responder = Callable[[str, list[Message], dict[str, Any] | None], Any]


class FakeLLMClient(LLMClient):
    name = "fake"

    def __init__(self, responder: Responder):
        self.responder = responder
        self.calls: list[tuple[str, str]] = []  # (agent, model)

    async def complete(self, spec: ModelSpec, messages: list[Message], *, temperature: float = 0.3,
                       max_tokens: int = 4096, json_schema: dict[str, Any] | None = None,
                       agent: str = "") -> LLMResponse:
        self.calls.append((agent, spec.model))
        out = self.responder(agent, messages, json_schema)
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
        return LLMResponse(text=text, provider="fake", model=spec.model, prompt_tokens=10, completion_tokens=10)

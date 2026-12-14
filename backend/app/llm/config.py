"""Typed loader for config/models.yaml (model routing, embeddings, retrieval and pipeline knobs)."""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from app.core.config import get_settings

_ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


def _expand_env(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        val = os.environ.get(m.group(1))
        return val if val not in (None, "") else (m.group(2) or "")

    return _ENV_PATTERN.sub(repl, text)


class OllamaProviderConfig(BaseModel):
    base_url: str = "http://localhost:11434"
    timeout_s: float = 900
    keep_alive: str = "5m"
    max_concurrency: int = 1


class GeminiProviderConfig(BaseModel):
    api_key_env: str = "GEMINI_API_KEY"
    base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    timeout_s: float = 300
    max_concurrency: int = 4
    max_retries: int = 5
    backoff_base_s: float = 2.0
    backoff_max_s: float = 60.0
    native_json_schema: bool = True


class ProvidersConfig(BaseModel):
    ollama: OllamaProviderConfig = OllamaProviderConfig()
    gemini: GeminiProviderConfig = GeminiProviderConfig()


class ModelSpec(BaseModel):
    provider: Literal["ollama", "gemini", "fake"]
    model: str
    num_ctx: int | None = None
    think: bool | None = None


class AgentRoute(BaseModel):
    model: str
    fallback: str | None = None
    temperature: float = 0.3
    max_tokens: int = 4096


class EmbeddingsConfig(BaseModel):
    backend: Literal["ollama", "sentence_transformers", "fake"] = "ollama"
    model: str = "qwen3-embedding:0.6b"
    query_instruction: str = ""
    use_query_instruction: bool = True
    batch_size: int = 16
    device: str = "auto"


class RerankerConfig(BaseModel):
    backend: Literal["qwen3", "cross_encoder", "none"] = "qwen3"
    model: str = "Qwen/Qwen3-Reranker-0.6B"
    instruction: str = "Given a query, judge whether the passage is relevant"
    device: str = "auto"
    batch_size: int = 8
    max_length: int = 1024


class RetrievalConfig(BaseModel):
    vector_k: int = 40
    keyword_k: int = 40
    rrf_k: int = 60
    rerank_candidates: int = 30
    final_k: int = 8
    translate_queries: bool = True


class IngestionConfig(BaseModel):
    parser: Literal["docling", "pypdfium2"] = "docling"
    low_text_threshold_chars: int = 200
    min_figure_px: int = 140
    max_vision_calls: int = 80
    page_image_scale: float = 1.6
    chunk_target_chars: int = 1400
    chunk_max_chars: int = 2200
    chunk_overlap_chars: int = 150


class PipelineConfig(BaseModel):
    max_generator_retries: int = 2
    max_calibration_rounds: int = 1
    generator_batch_size: int = 4
    validator_batch_size: int = 5
    duplicate_threshold: float = 0.92
    duplicate_check_threshold: float = 0.82
    coverage_covered_threshold: float = 0.60
    coverage_partial_threshold: float = 0.45


class ModelsConfig(BaseModel):
    providers: ProvidersConfig = ProvidersConfig()
    models: dict[str, ModelSpec]
    agents: dict[str, AgentRoute]
    embeddings: EmbeddingsConfig = EmbeddingsConfig()
    reranker: RerankerConfig = RerankerConfig()
    retrieval: RetrievalConfig = RetrievalConfig()
    ingestion: IngestionConfig = IngestionConfig()
    pipeline: PipelineConfig = PipelineConfig()
    extra: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_refs(self) -> ModelsConfig:
        for name, route in self.agents.items():
            for ref in (route.model, route.fallback):
                if ref is not None and ref not in self.models:
                    raise ValueError(f"agent '{name}' references unknown model '{ref}'")
        return self

    def route(self, agent: str) -> AgentRoute:
        if agent not in self.agents:
            raise KeyError(f"No route configured for agent '{agent}' in models.yaml")
        return self.agents[agent]


def load_models_config(path: Path | None = None) -> ModelsConfig:
    path = path or get_settings().models_config_path
    raw = yaml.safe_load(_expand_env(Path(path).read_text(encoding="utf-8")))
    return ModelsConfig.model_validate(raw)


@lru_cache
def get_models_config() -> ModelsConfig:
    return load_models_config()

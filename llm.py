"""Shared model constructors for reasoning, summarization, and memory."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from httpx import HTTPError
from langchain_core.embeddings import Embeddings
from langchain_ollama import ChatOllama, OllamaEmbeddings
from langchain_openai import ChatOpenAI
from ollama import Client, ResponseError

import config


class DeepSeekChat(ChatOpenAI):
    def with_structured_output(self, schema, *, method="function_calling", **kwargs):
        # DeepSeek Chat Completions supports named tools in non-thinking mode.
        return super().with_structured_output(schema, method=method, **kwargs)


def get_reasoning_llm(provider: str = "OpenAI GPT", temperature: float = 0.2) -> ChatOpenAI:
    """Use the selected provider for the supervisor, planner, critic, and writer."""
    prefix = config.REASONING_ENV_PREFIX.get(provider, "OPENAI")
    api_key = getattr(config, f"{prefix}_API_KEY")
    if not api_key:
        raise RuntimeError(f"{prefix}_API_KEY is not set. See .env.example.")
    options = {
        "model": getattr(config, f"{prefix}_MODEL"),
        "base_url": getattr(config, f"{prefix}_BASE_URL"),
        "api_key": api_key,
        "temperature": temperature,
        "timeout": config.REASONING_TIMEOUT_SECONDS,
    }
    if prefix == "DEEPSEEK":
        return DeepSeekChat(
            **options, use_responses_api=False, extra_body={"thinking": {"type": "disabled"}},
        )
    return ChatOpenAI(**options)


def get_local(model_name: str, temperature: float = 0.3) -> ChatOllama:
    """Researcher model: cheap local summarization/drafting via Ollama.

    A stuck or overloaded local model must not hang the whole research run,
    so requests are bounded and the caller (researcher_node) falls back to
    the raw snippet on any failure, including a timeout.
    """
    return ChatOllama(
        model=model_name,
        base_url=config.OLLAMA_BASE_URL,
        temperature=temperature,
        client_kwargs={"timeout": config.OLLAMA_TIMEOUT_SECONDS},
    )


def local_summary_available() -> bool:
    """Confirm the configured summary model is installed in the running server."""
    try:
        models = Client(host=config.OLLAMA_BASE_URL, timeout=2).list().models
    except (OSError, HTTPError, ResponseError):
        return False
    return any(item.model == config.DEFAULT_LOCAL_MODEL for item in models)


@lru_cache(maxsize=2)
def _fastembed_model(name: str, cache_dir: Path):
    from fastembed import TextEmbedding

    return TextEmbedding(model_name=name, cache_dir=cache_dir, threads=2)


class LocalEmbeddings(Embeddings):
    def __init__(self, name: str, cache_dir: Path):
        self.name = name
        self.cache_dir = cache_dir

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        model = _fastembed_model(self.name, self.cache_dir)
        return [vector.tolist() for vector in model.passage_embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        model = _fastembed_model(self.name, self.cache_dir)
        return next(model.query_embed(text)).tolist()


def get_memory_embeddings() -> Embeddings:
    if config.MEMORY_EMBEDDING_BACKEND == "fastembed":
        return LocalEmbeddings(config.MEMORY_EMBEDDING_MODEL, config.MEMORY_MODEL_CACHE_DIR)
    if config.MEMORY_EMBEDDING_BACKEND != "ollama":
        raise ValueError("MEMORY_EMBEDDING_BACKEND must be ollama or fastembed")
    return OllamaEmbeddings(
        model=config.MEMORY_EMBEDDING_MODEL,
        base_url=config.OLLAMA_BASE_URL,
        client_kwargs={"timeout": config.MEMORY_EMBEDDING_TIMEOUT_SECONDS},
    )

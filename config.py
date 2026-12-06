"""Environment-driven configuration for the research assistant."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# load_dotenv() never overrides variables already present in the OS
# environment, so a machine that already exports OPENAI_API_KEY /
# OPENAI_BASE_URL keeps using those values untouched.
load_dotenv()

OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

AGNES_API_KEY = os.environ.get("AGNES_API_KEY", "")
AGNES_BASE_URL = os.environ.get("AGNES_BASE_URL", "https://apihub.agnes-ai.com/v1")
AGNES_MODEL = os.environ.get("AGNES_MODEL", "agnes-2.5-flash")

DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")

REASONING_ENV_PREFIX = {"OpenAI GPT": "OPENAI", "Agnes 2.5 Flash": "AGNES", "DeepSeek": "DEEPSEEK"}


def configured_reasoning_providers() -> list[str]:
    return [
        provider for provider, prefix in REASONING_ENV_PREFIX.items()
        if globals()[f"{prefix}_API_KEY"].strip()
    ]


DEFAULT_REASONING_PROVIDER = next(
    (provider for provider in ("Agnes 2.5 Flash", "OpenAI GPT", "DeepSeek")
     if globals()[f"{REASONING_ENV_PREFIX[provider]}_API_KEY"]),
    "OpenAI GPT",
)

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
DEFAULT_LOCAL_MODEL = "qwen2.5:7b"

# a stuck local model or a hung API call must never freeze the whole run
REASONING_TIMEOUT_SECONDS = 60
OLLAMA_TIMEOUT_SECONDS = 90

# depth -> (# sub-questions, sources fetched per sub-question, max critic
# revision loops, hard ceiling on total researcher rounds)
DEPTH_PRESETS: dict[str, dict[str, int]] = {
    "Quick": {"num_subquestions": 2, "sources_per_subquestion": 2, "max_revisions": 0, "max_steps": 4},
    "Standard": {"num_subquestions": 4, "sources_per_subquestion": 3, "max_revisions": 1, "max_steps": 8},
    "Deep": {"num_subquestions": 6, "sources_per_subquestion": 4, "max_revisions": 2, "max_steps": 14},
}

# sources scoring below this trust score are dropped from the report entirely
MIN_TRUST_SCORE = 3.0

DATA_DIR = Path(__file__).parent / "data"
HISTORY_FILE = DATA_DIR / "history.json"

PROJECT_ROOT = Path(__file__).parent
PDF_FONT_PATH = Path(value).expanduser() if (value := os.environ.get("PDF_FONT_PATH")) else None
MEMORY_EMBEDDING_BACKEND = os.getenv("MEMORY_EMBEDDING_BACKEND", "fastembed").strip().lower()
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-zh-v1.5" if MEMORY_EMBEDDING_BACKEND == "fastembed" else "bge-m3"
MEMORY_EMBEDDING_MODEL = os.getenv("MEMORY_EMBEDDING_MODEL", "").strip() or DEFAULT_EMBEDDING_MODEL
MEMORY_MODEL_CACHE_DIR = Path(os.getenv("MEMORY_MODEL_CACHE_DIR") or DATA_DIR / "embedding-models").expanduser()
MEMORY_VECTOR_DB_DIR = Path(os.getenv("MEMORY_VECTOR_DB_DIR") or DATA_DIR / "vectors").expanduser()
MEMORY_ENABLED = os.getenv("MEMORY_ENABLED", "true").casefold() not in {"false", "0", "off"}
MEMORY_EMBEDDING_TIMEOUT_SECONDS = 12
try:
    MEMORY_TOP_K = min(20, max(1, int(os.getenv("MEMORY_TOP_K", "4"))))
except ValueError:
    MEMORY_TOP_K = 4

"""JSON history and its recoverable semantic index."""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock

import config
from llm import get_memory_embeddings
from vector_store import VectorStore, session_version

_HISTORY_LOCK = RLock()


def load_all_sessions() -> list[dict]:
    try:
        return json.loads(config.HISTORY_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []


def _write_sessions(sessions: list[dict]) -> None:
    config.HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=config.HISTORY_FILE.parent, mode="w", encoding="utf-8", delete=False,
    ) as temp:
        temp_path = Path(temp.name)
        try:
            json.dump(sessions, temp, indent=2, ensure_ascii=False)
            temp.close()
            temp_path.replace(config.HISTORY_FILE)
        finally:
            temp.close()
            temp_path.unlink(missing_ok=True)


def get_session(session_id: str) -> dict | None:
    return next((s for s in load_all_sessions() if s["id"] == session_id), None)


def _get_store() -> VectorStore:
    model = config.MEMORY_EMBEDDING_MODEL
    if config.MEMORY_EMBEDDING_BACKEND != "ollama":
        model = f"{config.MEMORY_EMBEDDING_BACKEND}:{model}"
    return VectorStore(config.MEMORY_VECTOR_DB_DIR, model, get_memory_embeddings())


def _index_warning(exc: Exception) -> str:
    backend = config.MEMORY_EMBEDDING_BACKEND
    if backend == "fastembed":
        hint = "请检查模型缓存和首次下载的网络连接，并确认已安装 uv sync --extra local-embedding。"
    elif backend == "ollama":
        hint = f"请检查索引目录和 Ollama，并运行 ollama pull {config.MEMORY_EMBEDDING_MODEL}。"
    else:
        hint = "请将 MEMORY_EMBEDDING_BACKEND 设置为 ollama 或 fastembed。"
    return f"向量记忆暂不可用（{type(exc).__name__}）。{hint}可在侧边栏重新索引历史报告。"


def save_session(
    query: str,
    depth: str,
    local_model: str,
    plan: list[str],
    sources: list[dict],
    report: str,
    session_id: str | None = None,
    *,
    reasoning_provider: str = "",
    parent_session_id: str | None = None,
    index_errors: list[str] | None = None,
) -> str:
    sid = session_id or str(uuid.uuid4())
    with _HISTORY_LOCK:
        history = load_all_sessions()
        existing = next((entry for entry in history if entry["id"] == sid), {})
        sessions = [entry for entry in history if entry["id"] != sid]
        session = {
            "id": sid, "timestamp": datetime.now(UTC).isoformat(),
            "query": query, "depth": depth, "local_model": local_model,
            "plan": plan, "sources": sources, "report": report, "reasoning_provider": reasoning_provider,
        }
        if parent_id := parent_session_id or existing.get("parent_session_id"):
            session["parent_session_id"] = parent_id
        _write_sessions([*sessions, session])
        if config.MEMORY_ENABLED:
            try:
                with _get_store() as store:
                    store.index_session(session)
            except Exception as exc:  # noqa: BLE001
                if index_errors is not None:
                    index_errors.append(_index_warning(exc))
    return sid


def delete_session(session_id: str) -> str | None:
    with _HISTORY_LOCK:
        _write_sessions([s for s in load_all_sessions() if s["id"] != session_id])
        if config.MEMORY_ENABLED or config.MEMORY_VECTOR_DB_DIR.exists():
            try:
                with _get_store() as store:
                    store.delete_session(session_id)
            except Exception as exc:  # noqa: BLE001
                return _index_warning(exc)
    return None


def search_memory(query: str) -> tuple[list[dict], str]:
    if not config.MEMORY_ENABLED:
        return [], "向量记忆已关闭。"
    with _HISTORY_LOCK:
        try:
            sessions = load_all_sessions()
            if not sessions:
                return [], "尚无可检索的历史报告。"
            with _get_store() as store:
                hits = store.search(query, [session_version(s) for s in sessions], config.MEMORY_TOP_K)
            if hits:
                return hits, f"召回 {len(hits)} 个历史片段，已传给 Planner。"
            return [], "当前历史暂无可用向量，可以从侧边栏重新索引。"
        except Exception as exc:  # noqa: BLE001
            return [], _index_warning(exc)


def reindex_history() -> tuple[int, int, str]:
    with _HISTORY_LOCK:
        sessions = load_all_sessions()
        if not config.MEMORY_ENABLED:
            return 0, len(sessions), "向量记忆已关闭。"
        indexed = 0
        try:
            with _get_store() as store:
                store.prune([session_version(s) for s in sessions])
                for session in sessions:
                    store.index_session(session)
                    indexed += 1
        except Exception as exc:  # noqa: BLE001
            return indexed, len(sessions), _index_warning(exc)
        return indexed, len(sessions), ""


def get_memory_status() -> dict:
    status = {
        "Embedding 后端": config.MEMORY_EMBEDDING_BACKEND,
        "Embedding 模型": config.MEMORY_EMBEDDING_MODEL,
        "历史会话": len(load_all_sessions()),
    }
    if not config.MEMORY_ENABLED:
        return {**status, "状态": "已关闭"}
    try:
        with _get_store() as store:
            store.embeddings.embed_query("ScholarAgent")
            return {**status, "索引片段": store.collection.count(), "状态": "向量库和 Embedding 可用"}
    except Exception as exc:  # noqa: BLE001
        return {**status, "状态": _index_warning(exc)}


def summarize_for_followup(session: dict, max_chars: int = 2000) -> str:
    return session.get("report", "")[:max_chars]

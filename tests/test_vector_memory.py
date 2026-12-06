from unittest.mock import Mock

import pytest

import config
import graph
import memory
from agents import planner, super_agent
from vector_store import split_report


class EmbeddingFixture:
    """Orthogonal stand-ins for two topics. Chroma performs the actual ranking."""

    def embed_documents(self, documents):
        return [[0.0, 1.0] if "astronomy" in text else [1.0, 0.0] for text in documents]

    def embed_query(self, query):
        assert query
        return [0.0, 1.0] if query == "celestial observations" else [1.0, 0.0]


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(config, "MEMORY_VECTOR_DB_DIR", tmp_path / "vectors")
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(config, "MEMORY_EMBEDDING_BACKEND", "ollama")
    monkeypatch.setattr(config, "MEMORY_TOP_K", 1)
    monkeypatch.setattr(memory, "get_memory_embeddings", EmbeddingFixture)
    with memory._get_store() as store:
        yield store


def test_persistent_cosine_ranking_and_sync(store):
    target = memory.save_session(
        "RAG 技术在长文档问答中的应用。", "Standard", "local", [], [],
        "# RAG\n\n## Analysis\n从长文档中检索相关片段。\n\n## Conclusion\n引用证据回答。",
    )
    other = memory.save_session("astronomy", "Quick", "local", [], [], "astronomy notes")
    query = "检索增强生成如何帮助大模型理解长文本？"
    hits, _ = memory.search_memory(query)
    assert hits[0]["session_id"] == target
    assert hits[0]["distance"] == pytest.approx(0)
    assert memory.search_memory("celestial observations")[0][0]["session_id"] == other
    assert memory.reindex_history() == (2, 2, "")
    assert store.collection.count() == 3
    memory.save_session("新问题", "Quick", "local", [], [], "更新后的内容", session_id=target)
    assert store.collection.count() == 2
    hits, _ = memory.search_memory(query)
    assert hits[0]["content"] == "更新后的内容"
    assert memory.delete_session(target) is None
    assert store.collection.count() == 1
    assert memory.get_session(target) is None
    assert memory.search_memory(query)[0][0]["session_id"] == other


def test_unavailable_embedding_keeps_json_and_hides_stale_index(store, monkeypatch):
    sid = memory.save_session("RAG", "Quick", "local", [], [], "Old body")
    monkeypatch.setattr(memory, "get_memory_embeddings", Mock(side_effect=ConnectionError))
    warnings = []
    memory.save_session("RAG", "Quick", "local", [], [], "New body", session_id=sid, index_errors=warnings)
    assert warnings and "ollama pull" in warnings[0]
    assert memory.get_session(sid)["report"] == "New body"
    assert "暂不可用" in memory.search_memory("question")[1]
    monkeypatch.setattr(memory, "get_memory_embeddings", EmbeddingFixture)
    assert memory.search_memory("question")[0] == []
    assert memory.reindex_history() == (1, 1, "")
    assert memory.search_memory("question")[0][0]["content"] == "New body"


def test_memory_reaches_actual_planner_prompt(store, monkeypatch):
    sid = memory.save_session("RAG", "Quick", "local", [], [], "Long document evidence")
    monkeypatch.setattr(super_agent, "get_reasoning_llm", Mock(side_effect=RuntimeError))
    llm = Mock()
    llm.with_structured_output.return_value.invoke.return_value = planner.PlanOutput(
        subquestions=["新资料"], rationale="结合历史线索",
    )
    monkeypatch.setattr(planner, "get_reasoning_llm", Mock(return_value=llm))
    from langgraph.checkpoint.memory import InMemorySaver
    thread = {"configurable": {"thread_id": "memory-test"}}
    workflow = graph.build_graph(InMemorySaver())
    state = graph.initial_state("检索增强生成如何帮助大模型理解长文本？", "Standard", "local", review_enabled=True)
    workflow.invoke(state, thread)
    assert workflow.get_state(thread).values["memory_hits"][0]["session_id"] == sid
    assert workflow.get_state(thread).interrupts
    prompt = llm.with_structured_output.return_value.invoke.call_args.args[0][-1][1]
    assert "Long document evidence" in prompt and sid in prompt


def test_report_chunking_preserves_body_and_excludes_references():
    chunks = split_report("# Title\n\n## Findings\n" + "证" * 2000 + "\n\n## References\nRAW LINK")
    assert len(chunks) == 3
    assert all(chunk.startswith("## Findings") for chunk in chunks)
    assert "".join(chunks).count("证") == 2000
    assert all("RAW LINK" not in chunk for chunk in chunks)

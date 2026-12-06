from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessageChunk
from test_plan_review import EDIT, QUERY
from test_vector_memory import EmbeddingFixture

import config
import memory
from agents import critic, planner, researcher, super_agent, writer


@pytest.fixture
def workbench_services(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(config, "MEMORY_VECTOR_DB_DIR", tmp_path / "vectors")
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(memory, "get_memory_embeddings", EmbeddingFixture)
    monkeypatch.setattr(config, "OPENAI_API_KEY", "fixture")

    def reasoning(module, result):
        llm = Mock()
        if callable(result):
            llm.with_structured_output.return_value.invoke.side_effect = result
        else:
            llm.with_structured_output.return_value.invoke.return_value = result
        monkeypatch.setattr(module, "get_reasoning_llm", Mock(return_value=llm))
        return llm

    reasoning(super_agent, super_agent.ResearchStrategy(
        research_mode="literature_review", task_complexity="high",
        use_web_search=True, use_arxiv_search=True, use_memory=True, research_strategy="查找长文档研究及评价证据。",
    ))
    reasoning(planner, planner.PlanOutput(subquestions=["长文档问答的检索策略"], rationale="先从方法入手。"))

    def assess(messages):
        has_metrics = EDIT in messages[-1][1]
        return critic.CritiqueOutput(
            sufficient=has_metrics,
            gaps=[] if has_metrics else ["缺少实验评价"],
            notes="补充评价指标后覆盖充分。" if has_metrics else "需要补查评价指标。",
        )
    reasoning(critic, assess)

    def sources(query, *, max_results):
        return [{
            "title": f"{query} 的测试证据", "url": "https://arxiv.org/abs/2005.11401/" + str(query == EDIT),
            "snippet": "长文档问答与实验评价指标（测试夹具）。", "source_type": "arxiv",
        }]

    monkeypatch.setattr(researcher, "web_search", sources)
    monkeypatch.setattr(researcher, "arxiv_search", sources)
    monkeypatch.setattr(researcher, "crossref_search", Mock(return_value=[]))
    monkeypatch.setattr(researcher, "_plan_queries", lambda _, question: [(question, "")])
    monkeypatch.setattr(researcher, "get_local", Mock(side_effect=ConnectionError))
    writer_llm = reasoning(writer, None)

    def fragments(messages):
        assert "Sub-questions researched" in messages[-1][1]
        yield AIMessageChunk(content="## Executive Summary\n长文档问答。\n\n")
        yield AIMessageChunk(content="## Key Findings\n实验评价指标 [1]。\n\n")
        yield AIMessageChunk(content="## Detailed Analysis\n评价检索与问答。\n\n")
        yield AIMessageChunk(content="## Limitations / Conflicting Information\n测试资料。\n\n## Conclusion\n检查评价。")

    writer_llm.stream.side_effect = fragments
    return QUERY, EDIT, writer_llm

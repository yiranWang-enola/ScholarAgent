from unittest.mock import Mock

import pytest

from agents import researcher, super_agent
from graph import _dispatch_research, initial_state


@pytest.mark.parametrize(("query", "history", "mode", "arxiv", "memory"), [
    ("介绍 RAG 的基本原理。", "", "overview", False, False),
    ("比较 RAG 论文的研究进展。", "", "literature_review", True, True),
    ("还有什么指标？", "之前的 RAG 研究", "followup", True, True),
])
def test_strategy_and_dispatch(monkeypatch, query, history, mode, arxiv, memory):
    monkeypatch.setattr(super_agent, "get_reasoning_llm", Mock(side_effect=RuntimeError))
    state = initial_state(query, "Standard", "local", previous_context=history)
    state.update(super_agent.super_agent_node(state))
    state.update(plan=["first", "second"], step_count=7)
    assert state["strategy"]["research_mode"] == mode
    assert state["strategy"]["use_memory"] is memory
    tasks = _dispatch_research(state)
    assert [task.arg["subquestion"] for task in tasks] == ["first"]
    assert tasks[0].arg["use_arxiv_search"] is arxiv


def test_structured_reply_controls_tools(monkeypatch):
    llm = Mock()
    llm.with_structured_output.return_value.invoke.return_value = super_agent.ResearchStrategy(
        research_mode="literature_review", task_complexity="high", use_web_search=False,
        use_arxiv_search=True, use_memory=False, research_strategy="Compare the papers",
    )
    monkeypatch.setattr(super_agent, "get_reasoning_llm", Mock(return_value=llm))
    state = initial_state("Question", "Quick", "local")
    state.update(super_agent.super_agent_node(state), plan=["Edited question"])
    web = Mock()
    papers = Mock(return_value=[])
    monkeypatch.setattr(researcher, "web_search", web)
    monkeypatch.setattr(researcher, "arxiv_search", papers)
    monkeypatch.setattr(researcher, "crossref_search", Mock(return_value=[]))
    monkeypatch.setattr(researcher, "_plan_queries", lambda _, question: [(question, "")])
    researcher.researcher_node(_dispatch_research(state)[0].arg)
    web.assert_not_called()
    papers.assert_called_once_with("Edited question", max_results=8)

from unittest.mock import Mock

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

import graph
from agents.plan_review import validate_plan

QUERY = "研究 RAG 技术在长文档问答中的应用。"
EDIT = "比较不同 RAG 方法在长文档问答中的实验评价指标。"


def test_review_resumes_both_rounds_with_edited_dispatch(monkeypatch, capsys):
    planner = Mock(return_value={"plan": ["待删除", "初始方法", "待改写"]})
    queried = Mock(side_effect=lambda payload: {
        "step_count": 1,
        "executed_questions": [payload["subquestion"]],
    })
    critic = Mock(side_effect=[
        {"critique": {"sufficient": False, "gaps": ["缺少实验评价"]}},
        {"critique": {"sufficient": True, "gaps": []}},
    ])
    monkeypatch.setattr(graph, "super_agent_node", lambda _state: {
        "strategy": {"plan_review_required": True, "use_arxiv_search": True, "use_memory": False},
        "max_steps": 4, "max_revisions": 2,
    })
    monkeypatch.setattr(graph, "planner_node", planner)
    monkeypatch.setattr(graph, "researcher_node", queried)
    monkeypatch.setattr(graph, "critic_node", critic)
    monkeypatch.setattr(graph, "writer_node", lambda state: {
        "final_report": "；".join(state["executed_questions"]),
    })
    workflow = graph.build_graph(InMemorySaver())
    thread = {"configurable": {"thread_id": "rag"}}
    state = graph.initial_state(QUERY, "Deep", "local", review_enabled=True)

    def stream(value):
        return list(workflow.stream(value, thread, stream_mode=["custom", "updates"]))

    stream(state)
    assert workflow.get_state(thread).interrupts[0].value["phase"] == "initial"
    queried.assert_not_called()
    edited = ["改写后的方法", "初始方法", "新增问题"]
    events = stream(Command(resume={"questions": edited}))
    dispatch = [event for mode, event in events if mode == "custom" and event["kind"] == "dispatch"]
    assert dispatch[0]["questions"] == edited
    assert workflow.get_state(thread).interrupts[0].value["gaps"] == ["缺少实验评价"]
    assert not workflow.get_state({"configurable": {"thread_id": "other"}}).values
    final_events = stream(Command(resume={"questions": [EDIT]}))
    assert any(
        event == {"kind": "dispatch", "round": 2, "questions": [EDIT]} for mode, event in final_events
        if mode == "custom"
    )
    assert {call.args[0]["subquestion"] for call in queried.call_args_list} == {*edited, EDIT}
    final = workflow.get_state(thread)
    assert EDIT in final.values["final_report"]
    assert final.values["step_count"] == 4
    assert not final.interrupts
    assert planner.call_count == 1
    with capsys.disabled():
        print(f"\n实际第 2 轮分派与 Researcher 入参：{queried.call_args_list[-1].args[0]['subquestion']}")


@pytest.mark.parametrize("questions", [[], [" ", ""], ["一", "二", "三"], "一"])
def test_invalid_edits(questions):
    with pytest.raises(ValueError):
        validate_plan(questions, 2)


def test_edit_order_and_duplicate_cleanup():
    assert validate_plan([" 后续 ", "开始", "后续", ""], 2) == ["后续", "开始"]

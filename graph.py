"""LangGraph wiring: planner -> researcher (parallel) -> critic -> reflector
-> {researcher again | writer}."""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, StreamWriter

from agents.critic import critic_node
from agents.memory_retrieval import memory_retrieval_node
from agents.plan_review import plan_review_node
from agents.planner import planner_node
from agents.reflector import reflector_node
from agents.researcher import researcher_node
from agents.super_agent import research_tasks, super_agent_node
from agents.writer import writer_node
from config import DEFAULT_REASONING_PROVIDER
from state import ResearchState


def _dispatch_research(state: ResearchState) -> str | list[Send]:
    """Fan out one parallel `researcher` run per sub-question."""
    strategy = state.get("strategy", {})
    use_web = strategy.get("use_web_search", True)
    use_arxiv = strategy.get("use_arxiv_search", True)
    if not (use_web or use_arxiv):
        return "critic"
    return [
        Send(
            "researcher",
            {
                "subquestion": subquestion,
                "local_model": state.get("local_model"),
                "reasoning_provider": state.get("reasoning_provider"),
                "sources_per_subquestion": state.get("sources_per_subquestion", 3),
                "use_web_search": use_web,
                "use_arxiv_search": use_arxiv,
            },
        )
        for subquestion in research_tasks(state)
    ] or "critic"


def _reflect_router(state: ResearchState) -> str:
    """Schedule the next review or finish after the deterministic stop decision."""
    strategy = state.get("strategy", {})
    has_search = strategy.get("use_web_search", True) or strategy.get("use_arxiv_search", True)
    if not (has_search and state.get("needs_more_research") and research_tasks(state)):
        return "writer"
    return "plan_review"


def _research_entry(state: ResearchState) -> str:
    return "memory_retrieval" if state["strategy"]["use_memory"] else "planner"


def _dispatch_node(state: ResearchState, writer: StreamWriter) -> dict:
    tasks = _dispatch_research(state)
    if isinstance(tasks, list):
        writer({
            "kind": "dispatch",
            "round": state.get("revision_count", 0) + 1,
            "questions": [task.arg["subquestion"] for task in tasks],
        })
    return {}


def _with_progress(name, node):
    def run(state, writer: StreamWriter):
        event = {"node": name, "question": state.get("subquestion")}
        writer({**event, "kind": "node_started"})
        result = node(state)
        writer({**event, "kind": "node_finished"})
        return result

    return run


def build_graph(checkpointer=None):
    graph = StateGraph(ResearchState)

    # These node name strings double as event keys in app.py's stream loop
    # (AGENT_LABELS); renaming a node here won't break the graph but will
    # silently drop its friendly label in the UI.
    graph.add_node("super_agent", _with_progress("super_agent", super_agent_node))
    graph.add_node("memory_retrieval", _with_progress("memory_retrieval", memory_retrieval_node))
    graph.add_node("planner", _with_progress("planner", planner_node))
    graph.add_node("researcher", _with_progress("researcher", researcher_node))
    graph.add_node("critic", _with_progress("critic", critic_node))
    graph.add_node("reflector", _with_progress("reflector", reflector_node))
    graph.add_node("plan_review", plan_review_node)
    graph.add_node("dispatch", _dispatch_node)
    graph.add_node("writer", writer_node)

    graph.add_edge(START, "super_agent")
    graph.add_conditional_edges("super_agent", _research_entry, ["memory_retrieval", "planner"])
    graph.add_edge("memory_retrieval", "planner")
    graph.add_edge("planner", "plan_review")
    graph.add_edge("plan_review", "dispatch")
    graph.add_conditional_edges("dispatch", _dispatch_research, ["researcher", "critic"])
    graph.add_edge("researcher", "critic")
    graph.add_edge("critic", "reflector")
    graph.add_conditional_edges("reflector", _reflect_router, ["plan_review", "writer"])
    graph.add_edge("writer", END)

    return graph.compile(checkpointer=checkpointer)


research_graph = build_graph()


def initial_state(
    query: str,
    depth: str,
    local_model: str,
    reasoning_provider: str = DEFAULT_REASONING_PROVIDER,
    uploaded_pdf_text: str = "",
    previous_context: str = "",
    review_enabled: bool = False,
) -> ResearchState:
    """Build a fully-seeded state dict so every reducer channel starts from a known value."""
    return {
        "query": query,
        "depth": depth,
        "local_model": local_model,
        "reasoning_provider": reasoning_provider,
        "uploaded_pdf_text": uploaded_pdf_text,
        "previous_context": previous_context,
        "review_enabled": review_enabled,
        "plan": [],
        "plan_rationale": "",
        "research_results": [{
            "subquestion": query,
            "title": "上传的参考文档",
            "url": "uploaded://document.pdf",
            "snippet": uploaded_pdf_text[:1000],
            "summary": uploaded_pdf_text[:1000],
            "source_type": "pdf",
            "published": None,
        }] if uploaded_pdf_text else [],
        "step_count": 0,
        "errors": [],
        "sources": [],
        "critique": {},
        "revision_count": 0,
        "needs_more_research": False,
        "pending_gaps": [],
        "final_report": "",
    }

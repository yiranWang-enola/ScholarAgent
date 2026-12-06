"""Pause at a reviewable plan and validate the resumed list."""

from langgraph.types import interrupt

from agents.super_agent import research_tasks
from state import ResearchState


def validate_plan(questions: list[str], limit: int) -> list[str]:
    if not isinstance(questions, list) or any(not isinstance(item, str) for item in questions):
        raise ValueError("请提供研究问题列表。")
    plan = list(dict.fromkeys(item.strip() for item in questions if item.strip()))
    if not 1 <= len(plan) <= limit:
        raise ValueError(f"请输入 1 至 {limit} 个不同的研究问题。")
    return plan


def plan_review_node(state: ResearchState) -> dict:
    if not state.get("strategy", {}).get("plan_review_required"):
        return {}

    supplemental = state.get("needs_more_research", False)
    remaining = state["max_steps"] - state.get("step_count", 0)
    suggested = list(dict.fromkeys(question.strip() for question in research_tasks(state) if question.strip()))
    if not suggested:
        suggested = [state["query"]]
    decision = interrupt({
        "phase": "supplemental" if supplemental else "initial",
        "round": state.get("revision_count", 0) + 1,
        "suggested": suggested,
        "gaps": state.get("critique", {}).get("gaps", []) if supplemental else [],
        "limit": remaining,
    })
    approved = suggested if decision.get("skip") is True else validate_plan(decision.get("questions"), remaining)
    return {"pending_gaps" if supplemental else "plan": approved}

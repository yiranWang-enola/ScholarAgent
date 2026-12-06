"""Classify a research request and enforce its dispatch budget."""

from typing import Literal

from pydantic import BaseModel

import config
from llm import get_reasoning_llm
from state import ResearchState


class ResearchStrategy(BaseModel):
    research_mode: Literal["overview", "literature_review", "followup", "general"]
    task_complexity: Literal["low", "medium", "high"]
    use_web_search: bool
    use_arxiv_search: bool
    use_memory: bool
    research_strategy: str


SYSTEM_PROMPT = (
    "Choose a research strategy. Use web for basic overviews, arXiv for scholarly "
    "questions and history for research extensions or when relevant prior findings may exist. "
    "Only disable both search tools for an explicit uploaded-document-only question. "
    "Write a brief task strategy in the user's language."
)


def _default_strategy(state: ResearchState) -> ResearchStrategy:
    query = state["query"].casefold()
    if state.get("previous_context"):
        mode, complexity = "followup", "medium"
    elif any(term in query for term in ("综述", "研究进展", "比较", "review", "literature", "compare")):
        mode, complexity = "literature_review", "high"
    elif query.startswith(("介绍", "什么是", "what is", "introduce", "explain")):
        mode, complexity = "overview", "low"
    else:
        mode, complexity = "general", "medium"
    descriptions = {
        "overview": "先检索基础定义和应用，聚焦概念解释。",
        "literature_review": "结合学术论文与网络资料，比较方法、证据与局限。",
        "followup": "参考既有研究，寻找能回答后续问题的新证据。",
        "general": "结合历史线索与外部证据，拆解问题并复核覆盖范围。",
    }
    return ResearchStrategy(
        research_mode=mode,
        task_complexity=complexity,
        use_web_search=True,
        use_arxiv_search=mode != "overview",
        use_memory=mode != "overview",
        research_strategy=descriptions[mode],
    )


def super_agent_node(state: ResearchState) -> dict:
    fallback = _default_strategy(state)
    strategy = fallback
    warnings = []
    try:
        llm = get_reasoning_llm(
            state.get("reasoning_provider", config.DEFAULT_REASONING_PROVIDER), temperature=0,
        ).with_structured_output(ResearchStrategy)
        prompt = (
            f"Query: {state['query']}\nDepth: {state.get('depth', 'Standard')}\n"
            f"Following up on a report: {bool(state.get('previous_context'))}\n"
            f"PDF supplied: {bool(state.get('uploaded_pdf_text'))}"
        )
        strategy = llm.invoke([("system", SYSTEM_PROMPT), ("human", prompt)])
        strategy = ResearchStrategy.model_validate(strategy)
    except Exception as exc:  # noqa: BLE001
        strategy = fallback
        warnings.append(f"SuperAgent 使用默认策略（{type(exc).__name__}）。")

    if state.get("previous_context"):
        strategy.research_mode = "followup"
        strategy.use_memory = True
    strategy.use_memory = strategy.use_memory and config.MEMORY_ENABLED
    academic_terms = ("论文", "文献", "综述", "算法", "评测", "数据集", "benchmark", "literature")
    query = state["query"].casefold()
    document_only = state.get("uploaded_pdf_text") and not (strategy.use_web_search or strategy.use_arxiv_search)
    if not document_only and any(term in query for term in academic_terms):
        strategy.use_arxiv_search = True
    if not (strategy.use_web_search or strategy.use_arxiv_search or state.get("uploaded_pdf_text")):
        strategy.use_web_search = True

    budget = config.DEPTH_PRESETS.get(state.get("depth", "Standard"), config.DEPTH_PRESETS["Standard"]).copy()
    if strategy.research_mode == "overview" and state.get("depth") != "Deep":
        budget["num_subquestions"] = min(2, budget["num_subquestions"])
        budget["sources_per_subquestion"] = min(2, budget["sources_per_subquestion"])
    selected = ["Planner"]
    if strategy.use_memory:
        selected.insert(0, "MemoryRetrieval")
    if strategy.use_web_search or strategy.use_arxiv_search:
        selected.append("Researcher")
    selected.extend(["Critic", "Writer"])
    return {
        **budget,
        "strategy": {
            **strategy.model_dump(),
            "selected_agents": selected,
            "plan_review_required": state.get("review_enabled", False),
        },
        "errors": warnings,
    }


def research_tasks(state: ResearchState) -> list[str]:
    """Keep the edited order while honoring the total remaining budget."""
    remaining = max(0, state.get("max_steps", 8) - state.get("step_count", 0))
    field = "pending_gaps" if state.get("needs_more_research") else "plan"
    return state.get(field, [])[:remaining]

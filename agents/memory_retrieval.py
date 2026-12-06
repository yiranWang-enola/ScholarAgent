"""Retrieve attributable report excerpts for the Planner."""

import memory
from state import ResearchState


def memory_retrieval_node(state: ResearchState) -> dict:
    hits, status = memory.search_memory(state["query"])
    return {"memory_hits": hits, "memory_status": status}

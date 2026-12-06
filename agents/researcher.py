"""Researcher agent: gathers sources per sub-question, summarizes via local Ollama model.

Runs as a LangGraph `Send` target, so it only ever sees the small payload
dict it was dispatched with (subquestion, model, source settings),
not the full graph state.
"""

from __future__ import annotations

import re

import httpx
from pydantic import BaseModel, Field

import config
from llm import get_local, get_reasoning_llm
from tools.arxiv import arxiv_search
from tools.papers import (
    article_evidence,
    can_read_original,
    crossref_search,
    matches_paper_title,
    pmc_locations,
    rank_academic_sources,
    resolve_paper,
)
from tools.search import web_search

SUMMARY_PROMPT = (
    "用简体中文写两到三句话，概括资料中能回答该研究问题的信息。"
    "保留专有名词，不补写资料未提供的结论。\n研究问题：{subquestion}\n\n题名：{title}\n资料：{snippet}"
)


class AcademicQuery(BaseModel):
    target: str = Field(description="Exact name copied from the question, or empty for a general search")
    query: str = Field(description="Short English paper title, author plus topic, or scholarly keyword phrase")


class AcademicQueries(BaseModel):
    searches: list[AcademicQuery] = Field(max_length=3)


ACADEMIC_SEARCH_PROMPT = (
    "Generate one to three distinct bibliographic searches. Split independently named works. "
    "For a named method or event, enter a real paper's exact title if known, without appending authors or dates. "
    "Otherwise write the exact target name and specific domain vocabulary. For general topics retain the main subject "
    "and search different evidence needs. Avoid generic filler and invented citations. Copy each named target verbatim "
    "from the user's question, or leave target empty for a general search."
)


def _plan_queries(provider: str, subquestion: str) -> list[tuple[str, str]]:
    llm = get_reasoning_llm(provider, temperature=0).with_structured_output(AcademicQueries)
    response = llm.invoke([
        ("system", ACADEMIC_SEARCH_PROMPT),
        ("human", subquestion),
    ])
    return list(dict.fromkeys(
        (entry.query.strip()[:160], entry.target.strip() if entry.target.casefold() in subquestion.casefold() else "")
        for entry in response.searches if entry.query.strip()
    ))


def _summarize(llm, subquestion: str, title: str, snippet: str) -> str:
    prompt = SUMMARY_PROMPT.format(subquestion=subquestion, title=title, snippet=snippet[:2000])
    response = llm.invoke(prompt)
    return (response.content or "").strip()


def _academic_queries(llm, subquestion: str) -> list[tuple[str, str]]:
    names = []
    if re.search(r"[\u4e00-\u9fff]", subquestion):
        names = list(dict.fromkeys(re.findall(r"[A-Za-z][A-Za-z0-9.-]{2,}(?: [A-Za-z0-9][A-Za-z0-9.-]+)*", subquestion)))[:3]
    prompt = (
        "Translate this question into 1 to 3 short scholarly searches. Use one line per search: "
        "target | exact paper title or topic keywords. For each supplied name, keep that spelling in the target "
        "column. Never rename a target. Use the real paper title if known, otherwise use 3 to 8 keywords. "
        "For a topic without a named target, put - before the pipe. Return only the lines.\n"
        f"Names to preserve: {', '.join(names) or '(none)'}\nQuestion: {subquestion}"
    )
    response = llm.bind(options={"num_predict": 180, "temperature": 0}).invoke(prompt)
    broad = []
    named = {}
    for line in str(response.text).splitlines():
        line = re.sub(r"^\s*(?:[0-9]+[.)]|[•*])\s+", "", line).strip(' \"\x60')
        parts = [part.strip(' \"\x60') for part in line.split("|") if part.strip()]
        if not parts or not re.search(r"[a-zA-Z]{3}", parts[-1]):
            continue
        query = parts[-1][:160]
        label = parts[0].casefold() if len(parts) > 1 else ""
        if names:
            for name in names:
                if label == name.casefold() or (not label and name.casefold() in query.casefold()):
                    named.setdefault(name, query)
        else:
            broad.append((query, ""))
    if names:
        return [(named.get(name, name), name) for name in names]
    return list(dict.fromkeys(broad))[:3] or [(subquestion, "")]


def _search_academic(query: str, target: str, k: int, use_web: bool, errors: list[str]) -> list[dict]:
    candidates = []
    count = max(8, k)
    lookups = [("Crossref", crossref_search, query), ("arXiv", arxiv_search, query)]
    if target and query.casefold() != target.casefold():
        title = query.replace('"', '')
        lookups[1] = ("arXiv", arxiv_search, f'ti:"{title}"')
    crossref_candidates = []
    for name, search, lookup in lookups:
        try:
            results = search(lookup, max_results=count)
            candidates.extend(results)
            if name == "Crossref":
                crossref_candidates = results
        except httpx.HTTPStatusError as exc:
            errors.append(f"{name} 检索失败（HTTP {exc.response.status_code}）：{query}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name} 检索失败（{type(exc).__name__}）：{query}")

    if target and query.casefold() != target.casefold() and not any(
        matches_paper_title(query, source) for source in crossref_candidates
    ):
        for lookup in (query, target):
            try:
                candidates.extend(crossref_search(lookup, max_results=count, title_only=True))
            except httpx.HTTPStatusError as exc:
                errors.append(f"Crossref 题名检索失败（HTTP {exc.response.status_code}）：{lookup}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"Crossref 题名检索失败（{type(exc).__name__}）：{lookup}")

    relevant = rank_academic_sources(query, candidates, target)
    if use_web and not any(source.get("snippet") or can_read_original(source) for source in relevant[:2]):
        try:
            lookup = f'"{target}" {query}' if target and target.casefold() not in query.casefold() else query
            discovered = web_search(lookup, max_results=max(6, k))
            relevant = rank_academic_sources(query, [*relevant, *discovered], target)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Web 检索失败（{type(exc).__name__}）：{query}")

    by_url = {}
    for source in relevant:
        by_url.setdefault(source["url"], source)
    ranked = list(by_url.values())[:max(4, k)]
    locations = {}
    if ranked and not can_read_original(ranked[0]):
        dois = tuple(sorted({source["doi"] for source in ranked if source.get("doi") and not can_read_original(source)}))
        try:
            locations = pmc_locations(dois)
        except (httpx.HTTPError, ValueError):
            pass
    resolved = {}
    for source in ranked:
        if (source.get("doi") or "").casefold() in locations:
            source = {**source, "url": locations[source["doi"].casefold()]}
        source = resolve_paper(source)
        key = source["url"]
        if key not in resolved or (source.get("snippet") and not resolved[key].get("snippet")):
            resolved[key] = source
    return list(resolved.values())[:max(3, k)]


def researcher_node(payload: dict) -> dict:
    subquestion = payload["subquestion"]
    local_model = payload.get("local_model") or config.DEFAULT_LOCAL_MODEL
    k = payload.get("sources_per_subquestion", 3)

    errors: list[str] = []
    raw_sources: list[dict] = []
    academic = payload.get("use_arxiv_search", True)
    queries = [(subquestion, "")]
    local_model_down = False
    llm = None
    if academic and payload.get("reasoning_provider"):
        try:
            queries = _plan_queries(payload["reasoning_provider"], subquestion) or queries
        except Exception as exc:  # noqa: BLE001
            errors.append(f"学术检索式规划失败（{type(exc).__name__}），改用本地关键词。")
    if academic and queries == [(subquestion, "")] and (
        re.search(r"[\u4e00-\u9fff]", subquestion) or len(subquestion.split()) > 10
    ):
        try:
            llm = get_local(local_model)
            queries = _academic_queries(llm, subquestion)
        except Exception as exc:  # noqa: BLE001
            local_model_down = True
            english_phrases = re.findall(r"[A-Za-z][A-Za-z0-9-]*(?: [A-Za-z0-9-]+){2,}", subquestion)
            queries = [(max(english_phrases, key=len, default=subquestion)[:160], "")]
            errors.append(f"学术关键词生成失败（{type(exc).__name__}），已用现有关键词检索。")

    if academic:
        batches = [
            _search_academic(query, target, k, payload.get("use_web_search", True), errors)
            for query, target in queries
        ]
        # Allocate the reading budget across queries before trying alternate articles.
        raw_sources = [source for batch in batches for source in batch[:1]]
        raw_sources.extend(source for batch in batches for source in batch[1:])
    elif payload.get("use_web_search", True):
        try:
            raw_sources.extend(web_search(subquestion, max_results=k))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Web 检索失败（{type(exc).__name__}）：{subquestion}")

    update = {"errors": errors, "step_count": 1, "executed_questions": [subquestion]}
    if not raw_sources:
        return {**update, "research_results": []}

    # Circuit breaker: once the local model fails once, stop retrying it for
    # the rest of this batch (each retry would re-wait the full timeout) and
    # fall back to the raw snippet for every remaining source instead.
    results = []
    references_only = []
    visited = set()
    pdf_attempts = 0
    for source in raw_sources:
        if not academic:
            source = resolve_paper(source)
        if source["url"] in visited:
            continue
        visited.add(source["url"])
        if pdf_attempts < max(3, k) and can_read_original(source):
            search_query = source.get("search_query", queries[0][0])
            source = article_evidence(source, f"{search_query}\n{subquestion}")
            pdf_attempts += 1
        summary = source.get("evidence_text") or source.get("snippet", "")
        if academic and not summary:
            references_only.append({**source, "subquestion": subquestion, "summary": ""})
            continue
        if summary and not local_model_down:
            try:
                if llm is None:
                    llm = get_local(local_model)
                summary = _summarize(llm, subquestion, source.get("title", ""), summary)
            except Exception as exc:  # noqa: BLE001
                local_model_down = True
                errors.append(
                    f"Ollama 模型 {local_model} 不可用（{type(exc).__name__}），使用原始摘要。"
                )
        results.append({**source, "subquestion": subquestion, "summary": summary})
        if academic and len(results) >= max(k, len(queries)):
            break

    if academic:
        results.extend(references_only[:max(0, max(k, len(queries)) - len(results))])

    return {**update, "research_results": results}

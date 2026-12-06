from agents.critic import _dedupe_and_score
from agents.writer import _build_references, _build_source_digest


def test_scholarly_versions_share_a_citation_and_keep_question_coverage():
    title = "Lost in the Middle: How Language Models Use Long Contexts"
    official = {
        "title": title, "url": "https://aclanthology.org/2024.tacl-1.9/",
        "doi": "10.1162/tacl_a_00638", "source_type": "academic",
        "evidence_scope": "full_text", "evidence_text": "A published passage.",
        "subquestion": "Model performance", "trust_score": 8,
    }
    preprint = {
        "title": title.replace(":", " -"), "url": "http://arxiv.org/abs/2307.03172v3",
        "source_type": "arxiv", "evidence_scope": "full_text",
        "evidence_text": "A preprint passage.", "subquestion": "Experimental design", "trust_score": 9,
    }
    distinct = {**official, "title": "A separate relevant paper with its own results",
                "url": "https://doi.org/10.1000/example", "doi": "10.1000/example"}
    sources = [preprint, official, distinct]
    scored = _dedupe_and_score({"research_results": sources})
    assert len(scored) == 2
    selected = next(source for source in scored if source["url"] == official["url"])
    assert selected["subquestions"] == ["Experimental design", "Model performance"]
    digest, included = _build_source_digest(sources)
    assert digest.count(title) == 1
    references = _build_references(included)
    assert "1. [" + title in references and "2. [A separate relevant paper" in references
    assert preprint["url"] not in references

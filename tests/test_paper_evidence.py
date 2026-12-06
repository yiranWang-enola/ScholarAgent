from unittest.mock import Mock

from fpdf import FPDF

from agents import critic, researcher, writer
from tools import papers


def test_legacy_acl_pdf_uses_canonical_id_and_readable_passages(monkeypatch):
    links = papers.paper_links("https://aclanthology.org/d19-1136/")
    assert links == ("https://aclanthology.org/D19-1136/", "https://aclanthology.org/D19-1136.pdf")
    assert papers.paper_links("https://other.test/D19-1136.pdf") is None
    assert papers.paper_links("https://aclanthology.org/2023.loresmt-1.17/")[1].endswith("2023.loresmt-1.17.pdf")
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=10)
    pdf.multi_cell(0, 6, "General introduction. " * 7)
    pdf.add_page()
    pdf.multi_cell(0, 6, "Sentence alignment experiments report precision, recall and F1 across benchmark datasets.")
    pdf.add_page()
    pdf.multi_cell(0, 6, "References\n" + "Unrelated citation. " * 7)
    monkeypatch.setattr(papers, "_acl_abstract", Mock(return_value=""))
    monkeypatch.setattr(papers, "_read_public_pdf", Mock(return_value=bytes(pdf.output())))
    evidence = papers.article_evidence({"url": links[0], "pdf_url": links[1]}, "sentence alignment F1")
    assert evidence["evidence_scope"] == "full_text"
    assert "[PDF p. 2]" in evidence["evidence_text"]
    assert "Unrelated citation" not in evidence["evidence_text"]


def test_crossref_metadata_alone_does_not_count_as_report_evidence(monkeypatch):
    response = Mock()
    response.json.return_value = {"message": {"items": [{
        "title": ["Vecalign"], "DOI": "10.18653/v1/d19-1136", "type": "proceedings-article",
    }]}}
    monkeypatch.setattr(papers.httpx, "get", Mock(return_value=response))
    records = papers.crossref_search("Vecalign", 1)
    assert records[0]["url"] == "https://aclanthology.org/D19-1136/"
    assert records[0]["evidence_scope"] == "metadata"
    assert writer._build_source_digest([{**records[0], "trust_score": 9}]) == ("", [])


def test_researcher_splits_named_papers_for_academic_channels(monkeypatch):
    model = Mock()
    model.bind.return_value.invoke.return_value.text = (
        "1. Vecalign | Vecalign sentence alignment F1\n2. Moore | Moore sentence alignment"
    )
    monkeypatch.setattr(researcher, "get_local", Mock(return_value=model))
    crossref, arxiv = Mock(return_value=[]), Mock(return_value=[])
    monkeypatch.setattr(researcher, "crossref_search", crossref)
    monkeypatch.setattr(researcher, "arxiv_search", arxiv)
    researcher.researcher_node({"subquestion": "比较 Vecalign 和 Moore 的评价指标", "use_web_search": False})
    model.bind.assert_called_once_with(options={"num_predict": 180, "temperature": 0})
    assert [call.args[0] for call in crossref.call_args_list if not call.kwargs.get("title_only")] == [
        "Vecalign sentence alignment F1", "Moore sentence alignment",
    ]
    assert [call.args[0] for call in arxiv.call_args_list] == [
        'ti:"Vecalign sentence alignment F1"',
        'ti:"Moore sentence alignment"',
    ]


def test_academic_ranking_rejects_unrelated_papers():
    candidates = [
        {"title": "Gravitational signals", "url": "https://arxiv.org/abs/gr-qc/9810059"},
        {"title": "A Program for Aligning Sentences in Bilingual Corpora", "authors": "Gale Church",
         "url": "https://doi.org/10.3115/981344.981367"},
    ]
    assert [item["title"] for item in papers.rank_academic_sources("Gale Church sentence alignment", candidates)] == [
        "A Program for Aligning Sentences in Bilingual Corpora",
    ]


def test_named_article_rejects_topical_mismatch_but_accepts_bibliographic_title():
    right = {"title": "Iterative, MT-based Sentence Alignment of Parallel Texts", "authors": "Sennrich Volk",
             "url": "https://aclanthology.org/W11-4624/"}
    wrong = {"title": "A Hybrid Approach to Sentence Alignment Using Genetic Algorithms",
             "url": "https://doi.org/10.1000/example"}
    assert not papers.rank_academic_sources("Bleualign sentence alignment", [wrong], "Bleualign")
    ranked = papers.rank_academic_sources("Iterative MT-based Sentence Alignment of Parallel Texts Sennrich Volk",
                                         [wrong, right], "Bleualign")
    assert [record["url"] for record in ranked] == [right["url"]]


def test_pmc_text_has_section_locator_and_counts_as_original_evidence(monkeypatch):
    monkeypatch.setattr(papers, "_read_pmc_body", lambda _: [
        ("Reporting", "Report the study selection criteria and describe the screening process."),
        ("Background", "Other information."),
    ])
    source = papers.article_evidence({"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC8005924/"}, "study screening")
    assert source["evidence_scope"] in papers.PRIMARY_EVIDENCE
    assert source["evidence_text"].startswith("[Section: Reporting]")


def test_resolver_prefers_verified_repository_id(monkeypatch):
    papers._doi_repository.cache_clear()
    response = Mock()
    response.json.return_value = {"externalIds": {"ACL": "P91-1023"}}
    monkeypatch.setattr(papers.httpx, "get", Mock(return_value=response))
    source = papers.resolve_paper({"url": "https://doi.org/10.3115/981344.981367", "doi": "10.3115/981344.981367"})
    assert source["pdf_url"] == "https://aclanthology.org/P91-1023.pdf"
    papers._doi_repository.cache_clear()


def test_literature_review_accepts_an_abstract_when_it_supports_the_question(monkeypatch):
    llm = Mock()
    llm.with_structured_output.return_value.invoke.return_value = critic.CritiqueOutput(sufficient=True, notes="Overview")
    monkeypatch.setattr(critic, "get_reasoning_llm", Mock(return_value=llm))
    result = critic.critic_node({
        "query": "句级对齐比较",
        "strategy": {"research_mode": "literature_review", "use_arxiv_search": True},
        "research_results": [{
            "title": "Paper abstract", "url": "https://arxiv.org/abs/2005.11401", "source_type": "arxiv",
            "snippet": "Only the abstract.", "summary": "Model-generated answer.",
        }],
    })
    assert result["critique"]["sufficient"]
    assert not result["critique"]["gaps"]
    prompt = llm.with_structured_output.return_value.invoke.call_args.args[0][-1][1]
    assert "论文摘要 · Only the abstract." in prompt
    assert "Model-generated answer." not in prompt


def test_literature_review_marks_uncovered_questions_even_with_a_relevant_abstract(monkeypatch):
    llm = Mock()
    llm.with_structured_output.return_value.invoke.return_value = critic.CritiqueOutput(sufficient=True, notes="Overview")
    monkeypatch.setattr(critic, "get_reasoning_llm", Mock(return_value=llm))
    result = critic.critic_node({
        "query": "Compare the methods",
        "executed_questions": ["Methods", "Datasets"],
        "strategy": {"research_mode": "literature_review", "use_arxiv_search": True},
        "research_results": [
            {"title": "Methods paper", "url": "https://arxiv.org/abs/2005.11401", "source_type": "arxiv",
             "subquestion": "Methods", "snippet": "The experiments use a controlled comparison."},
            {"title": "Dataset paper", "url": "https://doi.org/10.1000/datasets", "evidence_scope": "metadata",
             "subquestion": "Datasets"},
        ],
    })
    assert not result["critique"]["sufficient"]
    assert result["critique"]["gaps"] == ["补查可回答该子问题的文献或可靠资料：Datasets"]

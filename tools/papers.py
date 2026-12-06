"""Academic metadata search and evidence from public paper PDFs."""

from __future__ import annotations

import re
from functools import lru_cache
from html import unescape
from threading import BoundedSemaphore
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

import httpx
from pypdf.errors import PyPdfError

from tools.pdf_loader import extract_pdf_passages

_CROSSREF_REQUESTS = BoundedSemaphore(2)
_DOI_REQUESTS = BoundedSemaphore(1)
_PMC_REQUESTS = BoundedSemaphore(2)
_ARXIV_ID = re.compile(r"(?:[a-z][a-z0-9.-]*/[0-9]{7}|[0-9]{4}\.[0-9]{4,5})(?:v[0-9]+)?", re.IGNORECASE)
_ACL_ID = re.compile(r"(?:[A-Z][0-9]{2}-[0-9]+|[0-9]{4}\.[a-z0-9-]+-[a-z0-9.-]+\.[0-9]+)", re.IGNORECASE)
_PMC_ID = re.compile(r"PMC[0-9]+")
_SEARCH_STOP_WORDS = {
    "and", "are", "can", "for", "how", "with", "from", "the", "this", "what", "which", "were", "was",
    "method", "methods", "algorithm", "algorithms", "original", "paper", "papers", "study", "studies",
    "evaluation", "compare", "comparison", "results", "reported", "using", "used",
}
MAX_PDF_BYTES = 8 * 1024 * 1024
EVIDENCE_LABELS = {
    "full_text": "已读取论文 PDF 正文",
    "article_text": "已读取论文正文",
    "uploaded": "上传文档摘录",
    "abstract": "论文摘要",
    "snippet": "网页检索片段",
    "metadata": "论文题录",
}
PRIMARY_EVIDENCE = {"full_text", "article_text", "uploaded"}


def _acl_links(paper_id: str) -> tuple[str, str]:
    if paper_id[0].isalpha():
        paper_id = paper_id.upper()
    return f"https://aclanthology.org/{paper_id}/", f"https://aclanthology.org/{paper_id}.pdf"


def crossref_search(query: str, max_results: int, *, title_only: bool = False) -> list[dict]:
    field = "query.title" if title_only else "query.bibliographic"
    with _CROSSREF_REQUESTS:
        response = httpx.get(
            "https://api.crossref.org/works",
            params={field: query, "rows": max_results,
                    "select": "title,DOI,abstract,type,published,resource,author"},
            headers={"User-Agent": "ScholarAgent/0.2 (local scholarly research)"},
            timeout=7,
        )
    response.raise_for_status()
    records = []
    for item in response.json()["message"]["items"]:
        title = next(iter(item.get("title") or []), "")
        doi = item.get("DOI") or ""
        if not title or not re.fullmatch(r"10\.[0-9]{4,9}/[^\s<>]+", doi):
            continue
        if item.get("type") not in {"journal-article", "proceedings-article", "posted-content", "book-chapter"}:
            continue
        abstract = unescape(re.sub(r"<[^>]*>", " ", item.get("abstract") or ""))
        abstract = " ".join(abstract.split())[:1200]
        date_parts = ((item.get("published") or {}).get("date-parts") or [[]])[0]
        published = f"{date_parts[0]}-01-01" if date_parts else None
        acl_id = doi.split("/", 2)[-1]
        url = f"https://doi.org/{doi}"
        primary = ((item.get("resource") or {}).get("primary") or {}).get("URL", "")
        if doi.lower().startswith("10.18653/v1/") and _ACL_ID.fullmatch(acl_id):
            url, _ = _acl_links(acl_id)
        elif links := paper_links(primary):
            url, _ = links
        records.append({
            "title": title, "url": url, "doi": doi, "published": published,
            "authors": " ".join(author.get("family", "") for author in item.get("author") or []),
            "source_type": "academic", "snippet": abstract,
            "preprint": item.get("type") == "posted-content",
            "evidence_scope": "abstract" if abstract else "metadata",
        })
    return records


@lru_cache(maxsize=64)
def pmc_locations(dois: tuple[str, ...]) -> dict[str, str]:
    if not dois:
        return {}
    with _PMC_REQUESTS:
        response = httpx.get(
            "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/",
            params={"ids": ",".join(dois), "format": "json", "tool": "ScholarAgent"},
            timeout=7,
        )
    response.raise_for_status()
    return {
        record["doi"].casefold(): f"https://pmc.ncbi.nlm.nih.gov/articles/{record['pmcid']}/"
        for record in response.json().get("records", [])
        if record.get("doi") and _PMC_ID.fullmatch(record.get("pmcid", ""))
    }


def paper_links(url: str) -> tuple[str, str] | None:
    """Construct trusted landing/PDF links from a recognized repository record."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        return None
    path = parsed.path.strip("/")
    if parsed.hostname in {"arxiv.org", "www.arxiv.org"} and "/" in path:
        section, paper_id = path.split("/", 1)
        paper_id = paper_id.removesuffix(".pdf")
        if section in {"abs", "pdf"} and _ARXIV_ID.fullmatch(paper_id):
            return f"https://arxiv.org/abs/{paper_id}", f"https://arxiv.org/pdf/{paper_id}"
    if parsed.hostname in {"aclanthology.org", "www.aclanthology.org"}:
        paper_id = path.removesuffix(".pdf")
        if _ACL_ID.fullmatch(paper_id):
            return _acl_links(paper_id)
    if parsed.hostname == "doi.org" and path.lower().startswith("10.18653/v1/"):
        paper_id = path.split("/", 2)[-1]
        if _ACL_ID.fullmatch(paper_id):
            return _acl_links(paper_id)
    return None


def _keyword_set(text: str) -> set[str]:
    terms = set(re.findall(r"[^\W_]{2,}", text.casefold())) - _SEARCH_STOP_WORDS
    words = set()
    for term in terms:
        characters = re.findall(r"[\u3400-\u9fff]+|[^\u3400-\u9fff]+", term)
        for word in characters:
            if re.search(r"[\u3400-\u9fff]", word):
                words.update(word[i:i + 2] for i in range(len(word) - 1))
            elif len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "is")):
                words.add(word[:-1])
            else:
                words.add(re.sub(r"(?<=\w{4})(?:ing|ment|ed)$", "", word))
    return words


def matches_paper_title(query: str, source: dict) -> bool:
    title = _keyword_set(source.get("title", ""))
    return len(title) >= 3 and _keyword_set(query) == title


def rank_academic_sources(query: str, sources: list[dict], target: str = "") -> list[dict]:
    """Reject results with weak topical overlap and rank the remaining papers."""
    keywords = _keyword_set(query)
    name = _keyword_set(target)
    ranked = []
    for source in sources:
        title = _keyword_set(source.get("title", ""))
        authors = _keyword_set(source.get("authors", ""))
        body = _keyword_set(source.get("snippet", ""))
        match = keywords & (title | authors | body)
        title_matches = len(keywords & title)
        named_match = bool(name and name <= title | authors | body)
        if keywords and (not title_matches or len(match) < min(2, len(keywords))):
            continue
        # A named work may be indexed under its publication title instead of its alias.
        bibliographic_match = (
            title_matches >= 4 and 4 * title_matches >= 3 * len(keywords - authors - name) and len(title - keywords) <= 2
        ) or (title_matches >= 2 and len((keywords - title) & authors) >= 2)
        if name and not (named_match or bibliographic_match):
            continue
        if not name and (3 * len(match) < 2 * len(keywords) or len(keywords & (title | authors)) < min(2, len(keywords))):
            continue
        score = (
            matches_paper_title(query, source),
            3 * title_matches + len(match),
            -len(title - keywords),
            named_match,
            source.get("source_type") in {"academic", "arxiv"} and not source.get("preprint"),
            bool(source.get("snippet")) or can_read_original(source),
        )
        ranked.append((score, {**source, "search_query": query}))
    return [source for _, source in sorted(ranked, key=lambda entry: entry[0], reverse=True)]


@lru_cache(maxsize=64)
def _doi_repository(doi: str) -> tuple[str, str] | None:
    route = quote(doi, safe="/")
    with _DOI_REQUESTS:
        response = httpx.get(
            f"https://api.semanticscholar.org/graph/v1/paper/DOI:{route}",
            params={"fields": "externalIds,openAccessPdf"},
            timeout=6,
        )
    response.raise_for_status()
    record = response.json()
    identifiers = record.get("externalIds") or {}
    acl_id = identifiers.get("ACL", "")
    if _ACL_ID.fullmatch(acl_id):
        return _acl_links(acl_id)
    arxiv_id = identifiers.get("ArXiv", "")
    if _ARXIV_ID.fullmatch(arxiv_id):
        return paper_links(f"https://arxiv.org/abs/{arxiv_id}")
    return paper_links((record.get("openAccessPdf") or {}).get("url") or "")


def resolve_paper(source: dict) -> dict:
    links = paper_links(source["url"])
    if not links and source.get("doi") and not _pmc_id(source["url"]):
        try:
            links = _doi_repository(source["doi"])
        except (httpx.HTTPError, ValueError, TypeError):
            pass
    if not links:
        return source
    landing, pdf_url = links
    return {**source, "url": landing, "pdf_url": pdf_url}


def _pmc_id(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme == "https" and parsed.hostname == "pmc.ncbi.nlm.nih.gov":
        match = re.fullmatch(r"/articles/(PMC[0-9]+)/?", parsed.path)
        if match:
            return match[1]
    return ""


def can_read_original(source: dict) -> bool:
    return bool(paper_links(source["url"]) or _pmc_id(source["url"]))


@lru_cache(maxsize=32)
def _acl_abstract(url: str) -> str:
    response = httpx.get(url, timeout=6, follow_redirects=False)
    response.raise_for_status()
    match = re.search(
        r'<div\b[^>]*\bclass="[^"]*\bacl-abstract\b[^"]*"[^>]*>(.*?)</div>',
        response.text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if not match:
        return ""
    html = re.sub(r"<h[1-6]\b[^>]*>.*?</h[1-6]>", " ", match[1], flags=re.DOTALL | re.IGNORECASE)
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", html)).split())[:1200]


@lru_cache(maxsize=8)
def _read_pmc_body(pmcid: str) -> list[tuple[str, str]]:
    with _PMC_REQUESTS, httpx.stream(
        "GET", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
        params={"db": "pmc", "id": pmcid.removeprefix("PMC"), "retmode": "xml"},
        timeout=8, follow_redirects=False,
    ) as response:
        response.raise_for_status()
        payload = bytearray()
        for chunk in response.iter_bytes(chunk_size=64 * 1024):
            payload.extend(chunk)
            if len(payload) > MAX_PDF_BYTES:
                raise ValueError("Article XML exceeds the download limit")
    body = ElementTree.fromstring(payload).find(".//body")
    if body is None:
        return []
    passages = []
    for section in [body, *body.iter("sec")]:
        title = section.findtext("title") or "正文"
        for element in section.findall("p"):
            passage = " ".join("".join(element.itertext()).split())
            if len(passage) >= 80:
                passages.append((title, passage))
    return passages


@lru_cache(maxsize=8)
def _read_public_pdf(url: str) -> bytes:
    with httpx.stream("GET", url, timeout=8, follow_redirects=False) as response:
        response.raise_for_status()
        payload = bytearray()
        for chunk in response.iter_bytes(chunk_size=64 * 1024):
            payload.extend(chunk)
            if len(payload) > MAX_PDF_BYTES:
                raise ValueError("Paper PDF exceeds the download limit")
    if not payload.startswith(b"%PDF-"):
        raise ValueError("Repository response is not a PDF")
    return bytes(payload)


def article_evidence(source: dict, query: str) -> dict:
    """Attach located excerpts when the linked original can be read."""
    if pmcid := _pmc_id(source.get("url", "")):
        try:
            passages = _read_pmc_body(pmcid)
        except (httpx.HTTPError, OSError, ValueError, ElementTree.ParseError):
            return source
        words = _keyword_set(query)
        ranked = sorted(passages, key=lambda item: len(words & _keyword_set(item[1])), reverse=True)
        if ranked:
            excerpt = "\n\n".join(f"[Section: {title}] {passage[:640]}" for title, passage in ranked[:3])
            return {**source, "evidence_scope": "article_text", "evidence_text": excerpt}
        return source
    pdf_url = source.get("pdf_url")
    repository_links = paper_links(source.get("url", ""))
    if not repository_links or repository_links[1] != pdf_url:
        return source
    if urlsplit(repository_links[0]).hostname == "aclanthology.org" and evidence_scope(source) in {"metadata", "snippet"}:
        try:
            if abstract := _acl_abstract(repository_links[0]):
                source = {**source, "snippet": abstract, "evidence_scope": "abstract"}
        except (httpx.HTTPError, ValueError):
            pass
    try:
        original = extract_pdf_passages(_read_public_pdf(pdf_url), query)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {404, 410}:
            return {key: value for key, value in source.items() if key != "pdf_url"}
        return source
    except (httpx.HTTPError, OSError, PyPdfError, ValueError):
        return source
    if not original:
        return source
    return {**source, "evidence_scope": "full_text", "evidence_text": original}


def evidence_scope(source: dict) -> str:
    if source.get("evidence_scope") in EVIDENCE_LABELS:
        return source["evidence_scope"]
    return {"arxiv": "abstract", "pdf": "uploaded"}.get(source.get("source_type"), "snippet")


def evidence_prompt(source: dict) -> str:
    passage = source.get("evidence_text") or source.get("snippet") or source.get("summary") or ""
    text = f"{EVIDENCE_LABELS[evidence_scope(source)]} · {passage}"
    if source.get("evidence_text") and source.get("snippet") and source.get("source_type") in {"arxiv", "academic"}:
        text += f"\n论文摘要 · {source['snippet'][:700]}"
    return text

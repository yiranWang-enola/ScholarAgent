"""Group alternate records of the same scholarly work before numbering sources."""

import re
import unicodedata
from urllib.parse import urlsplit

from tools.papers import PRIMARY_EVIDENCE, evidence_scope


def _identifiers(source):
    url = urlsplit(source["url"])
    doi = (source.get("doi") or (url.path.strip("/") if url.hostname == "doi.org" else "")).casefold()
    keys = {("doi", doi.removeprefix("https://doi.org/"))} if doi else set()
    if url.hostname in {"arxiv.org", "www.arxiv.org"}:
        arxiv_id = re.sub(r"v\d+$", "", url.path.strip("/").partition("/")[2].removesuffix(".pdf"))
        if arxiv_id:
            keys.add(("arxiv", arxiv_id))
    if url.hostname in {"aclanthology.org", "www.aclanthology.org"}:
        keys.add(("acl", url.path.strip("/").removesuffix(".pdf").casefold()))
    return keys


def _title(source):
    text = unicodedata.normalize("NFKC", source.get("title") or "").casefold()
    words = re.findall(r"[^\W_]+", text)
    return " ".join(words) if len(words) >= 5 else ""


def _match(left, right):
    if left["url"] == right["url"] or _identifiers(left) & _identifiers(right):
        return True
    if left.get("source_type") not in {"academic", "arxiv"} or right.get("source_type") not in {"academic", "arxiv"}:
        return False
    left_dois = {value for key, value in _identifiers(left) if key == "doi" and "arxiv" not in value}
    right_dois = {value for key, value in _identifiers(right) if key == "doi" and "arxiv" not in value}
    return not (left_dois and right_dois and left_dois != right_dois) and bool(_title(left)) and _title(left) == _title(right)


def _preference(source):
    scope = evidence_scope(source)
    return (
        scope in PRIMARY_EVIDENCE,
        bool(source.get("snippet") or source.get("summary")),
        source.get("source_type") == "academic" and not source.get("preprint"),
        source.get("trust_score", 0),
    )


def deduplicate_sources(sources):
    groups = []
    for source in sources:
        if not source.get("url"):
            continue
        matches = [group for group in groups if any(_match(source, member) for member in group)]
        if not matches:
            groups.append([source])
            continue
        matches[0].append(source)
        for group in matches[1:]:
            matches[0].extend(group)
            groups.remove(group)
    return [
        {
            **max(group, key=_preference),
            "subquestions": list(dict.fromkeys(
                question for source in group
                for question in [source.get("subquestion"), *source.get("subquestions", [])]
                if question
            )),
        }
        for group in groups
    ]

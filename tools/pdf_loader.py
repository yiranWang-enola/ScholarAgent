"""Extract text from an uploaded PDF."""

from __future__ import annotations

import io
import re
import textwrap

from pypdf import PdfReader


def extract_pdf_text(file_bytes: bytes, max_chars: int = 20_000) -> str:
    """Return concatenated page text from a PDF, truncated to max_chars. Raises on failure."""
    reader = PdfReader(io.BytesIO(file_bytes))
    pages = [page.extract_text() or "" for page in reader.pages]
    text = "\n".join(pages).strip()
    return text[:max_chars]


def extract_pdf_passages(file_bytes: bytes, query: str) -> str:
    """Return short, page-numbered excerpts selected from the PDF text."""
    reader = PdfReader(io.BytesIO(file_bytes))
    words = set(re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2}", query.casefold()))
    words -= {"the", "for", "and", "how", "this", "with", "from", "into"}
    experimental = {"experiment", "experiments", "evaluation", "results", "benchmark", "f1", "precision", "recall",
                    "dataset", "实验", "评测", "指标", "结果"}
    candidates = []
    for page_number, page in enumerate(reader.pages[:50], 1):
        raw_text = page.extract_text() or ""
        references = re.search(r"(?im)^\s*(?:[0-9]+\s+)?references\s*$", raw_text)
        text = " ".join(raw_text[:references.start()].split()) if references else " ".join(raw_text.split())
        for passage in textwrap.wrap(text, width=640, break_long_words=False, break_on_hyphens=False):
            if len(passage) < 80:
                continue
            vocabulary = set(re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2}", passage.casefold()))
            priority = len(words & vocabulary)
            if words & experimental and vocabulary & experimental:
                priority += min(4, len(vocabulary & experimental))
            candidates.append((priority, page_number, passage[:640]))
        if references:
            break
    candidates.sort(key=lambda candidate: candidate[0], reverse=True)
    selected = []
    pages = set()
    for _, page, passage in candidates:
        if page not in pages:
            selected.append((page, passage))
            pages.add(page)
        if len(selected) == 3:
            break
    return "\n\n".join(f"[PDF p. {page}] {text}" for page, text in sorted(selected))

"""Chroma cosine index for derived report paragraphs."""

from hashlib import sha256
from pathlib import Path

from langchain_core.embeddings import Embeddings

COLLECTION_PREFIX = "scholaragent_reports_"


def split_report(report: str, size: int = 900) -> list[str]:
    chunks = []
    section = ""
    paragraphs = []

    def flush():
        text = "\n".join(paragraphs).strip()
        while text:
            end = len(text)
            if end > size:
                end = max(text.rfind(" ", size // 2, size), text.rfind("\n", size // 2, size))
                end = size if end == -1 else end
            chunks.append(f"{section}\n{text[:end].strip()}".strip())
            text = text[end:].lstrip()
        paragraphs.clear()

    for line in report.splitlines():
        if line.startswith("## "):
            flush()
            section = line.strip()
            if section.casefold() in {"## references", "## 参考资料", "## 参考文献"}:
                break
        elif not line.strip():
            flush()
        elif not line.startswith("# "):
            paragraphs.append(line)
    flush()
    return chunks


def session_version(session: dict) -> str:
    key = "\0".join((session["id"], session.get("timestamp", ""), session.get("report", "")))
    return sha256(key.encode("utf-8")).hexdigest()


class VectorStore:
    def __init__(self, directory: Path, model: str, embeddings: Embeddings):
        import chromadb

        self.client = chromadb.PersistentClient(path=str(directory))
        name = COLLECTION_PREFIX + sha256(model.encode("utf-8")).hexdigest()[:16]
        self.collection = self.client.get_or_create_collection(
            name=name, configuration={"hnsw": {"space": "cosine"}}, embedding_function=None,
        )
        self.embeddings = embeddings

    def __enter__(self):
        return self

    def __exit__(self, *_exception):
        self.client.close()

    def index_session(self, session: dict) -> None:
        sid = session["id"]
        report = session.get("report", "")
        chunks = split_report(report)
        version = session_version(session)
        if chunks:
            segments = [f"{sid}:{index}" for index in range(len(chunks))]
            existing = self.collection.get(where={"version": version}, include=[])["ids"]
            if set(existing) != set(segments):
                first_line = report.partition("\n")[0]
                title = first_line.removeprefix("# ").strip() if first_line.startswith("# ") else session["query"]
                metadata = [{
                    "session_id": sid, "query": session["query"], "title": title,
                    "source_type": "report", "timestamp": session.get("timestamp", ""),
                    "chunk_index": index, "version": version,
                } for index in range(len(chunks))]
                vectors = []
                for offset in range(0, len(chunks), 64):
                    vectors.extend(self.embeddings.embed_documents([
                        f"{session['query']}\n{title}\n{chunk}" for chunk in chunks[offset:offset + 64]
                    ]))
                if len(vectors) != len(chunks):
                    raise ValueError("Embedding provider returned an unexpected number of vectors")
                batch_size = self.client.get_max_batch_size()
                for offset in range(0, len(chunks), batch_size):
                    batch = slice(offset, offset + batch_size)
                    self.collection.upsert(
                        ids=segments[batch], documents=chunks[batch], embeddings=vectors[batch], metadatas=metadata[batch],
                    )
        self.collection.delete(where={"$and": [{"session_id": sid}, {"version": {"$ne": version}}]})

    def search(self, query: str, versions: list[str], limit: int) -> list[dict]:
        if not versions or not self.collection.count():
            return []
        result = self.collection.query(
            query_embeddings=[self.embeddings.embed_query(query)], n_results=limit,
            where={"version": {"$in": versions}}, include=["documents", "metadatas", "distances"],
        )
        return [
            {**metadata, "memory_id": mid, "content": content, "distance": distance}
            for mid, content, metadata, distance in zip(
                result["ids"][0], result["documents"][0], result["metadatas"][0], result["distances"][0],
                strict=True,
            )
        ]

    def delete_session(self, session_id: str) -> None:
        for listed in self.client.list_collections():
            if listed.name.startswith(COLLECTION_PREFIX):
                collection = self.client.get_collection(listed.name, embedding_function=None)
                collection.delete(where={"session_id": session_id})

    def prune(self, versions: list[str]) -> None:
        for listed in self.client.list_collections():
            if listed.name.startswith(COLLECTION_PREFIX):
                collection = self.client.get_collection(listed.name, embedding_function=None)
                if versions:
                    collection.delete(where={"version": {"$nin": versions}})
                elif collection.count():
                    collection.delete(ids=collection.get(include=[])["ids"])

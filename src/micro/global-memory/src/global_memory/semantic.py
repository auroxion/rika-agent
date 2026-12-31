"""Semantic recall for global memory: a second signal beside the keyword index.

Memory was recalled with SQLite FTS5 and bm25 only, so a note that says "hates
coriander" was invisible to a question about "food dislikes". This adds vectors
without taking anything away:

* the vectors live in the same SQLite file, keyed to the node and the revision
  they were computed from, so a revised note stops matching its old meaning;
* recall fuses the semantic ranking with the existing keyword ranking instead of
  replacing it, and every scope and consent rule still applies to a semantic
  hit, because the filter runs on the node, not on the search;
* with no embedding model configured there is no embedder, no network call and
  no error: the code path is the keyword one it has always been.

The only dependency is the standard library. Embeddings are requested from an
OpenAI-compatible ``/embeddings`` endpoint with ``urllib``, which is how the
provider adapters in this tree already talk to the world, and the vector is
packed as float32 into the store.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from desktop_store import DesktopStore, MemoryNodeRecord

_LOG = logging.getLogger(__name__)

#: One request's budget. An embedding call sits on the write path of a memory
#: capture, so it is deliberately short: a slow provider must not stall a note.
DEFAULT_TIMEOUT_SECONDS = 20.0
DEFAULT_BATCH_SIZE = 32
#: Reciprocal-rank-fusion constant. 60 is the value from the original TREC work
#: and needs no tuning per corpus, which is the point of using it here.
RRF_K = 60


class EmbeddingError(RuntimeError):
    """The embedding provider could not produce a vector."""


class Embedder(Protocol):
    """The one thing memory needs from an embedding model."""

    model_id: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


@dataclass(frozen=True, slots=True)
class EmbeddingConfig:
    """Where an embedding request goes and how it is shaped."""

    model_id: str
    base_url: str
    api_key: str = ""
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    batch_size: int = DEFAULT_BATCH_SIZE

    def __post_init__(self) -> None:
        if not self.model_id.strip():
            raise ValueError("an embedding model id is required")
        if not self.base_url.strip():
            raise ValueError("an embedding base URL is required")
        if self.timeout <= 0:
            raise ValueError("embedding timeout must be positive")
        if self.batch_size < 1:
            raise ValueError("embedding batch size must be at least 1")


class OpenAICompatibleEmbedder:
    """``POST {base_url}/embeddings`` with the standard request shape."""

    def __init__(self, config: EmbeddingConfig) -> None:
        self._config = config

    @property
    def model_id(self) -> str:
        return self._config.model_id

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        inputs = [str(text) for text in texts]
        if not inputs:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(inputs), self._config.batch_size):
            vectors.extend(self._request(inputs[start : start + self._config.batch_size]))
        return vectors

    def _request(self, batch: Sequence[str]) -> list[list[float]]:
        url = self._config.base_url.rstrip("/") + "/embeddings"
        body = json.dumps({"model": self._config.model_id, "input": list(batch)}).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._config.api_key:
            headers["Authorization"] = f"Bearer {self._config.api_key}"
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self._config.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = ""
            try:
                detail = error.read().decode("utf-8", errors="replace")[:400]
            except Exception:  # noqa: BLE001 - a body that cannot be read is not the failure
                detail = ""
            raise EmbeddingError(f"embedding provider returned HTTP {error.code}: {detail}") from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise EmbeddingError(f"embedding provider is unreachable: {error}") from error
        except json.JSONDecodeError as error:
            raise EmbeddingError("embedding provider returned a body that is not JSON") from error
        return _vectors_from_payload(payload)


def _vectors_from_payload(payload: Any) -> list[list[float]]:
    if not isinstance(payload, dict):
        raise EmbeddingError("embedding provider returned an unexpected payload")
    data = payload.get("data")
    if not isinstance(data, list) or not data:
        raise EmbeddingError("embedding provider returned no vectors")
    ordered = sorted(
        (item for item in data if isinstance(item, dict)),
        key=lambda item: item.get("index", 0) if isinstance(item.get("index", 0), int) else 0,
    )
    vectors: list[list[float]] = []
    for item in ordered:
        embedding = item.get("embedding")
        if not isinstance(embedding, list) or not embedding:
            raise EmbeddingError("embedding provider returned an empty vector")
        vectors.append([float(value) for value in embedding])
    return vectors


def content_digest(text: str) -> str:
    """What the indexer compares before spending a request on a node again."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    """Cosine similarity, or 0.0 for vectors that cannot be compared."""
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a, b in zip(left, right):
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm <= 0.0 or right_norm <= 0.0:
        return 0.0
    return dot / (math.sqrt(left_norm) * math.sqrt(right_norm))


class SemanticIndex:
    """Vectors for memory nodes, stored beside the nodes themselves."""

    def __init__(self, store: DesktopStore) -> None:
        self._store = store

    def index_node(self, node: MemoryNodeRecord, embedder: Embedder, *, force: bool = False) -> bool:
        """Embed one node revision, skipping work that is already done.

        Returns whether a vector was written. A node with no text (a directory)
        and a node whose stored vector already matches this revision and digest
        are both skipped rather than re-requested.
        """
        text = _embedding_text(node)
        if not text:
            return False
        digest = content_digest(text)
        if not force:
            existing = self._store.get_memory_embedding(node.node_id, embedder.model_id)
            if existing is not None and existing.revision == node.revision and existing.content_sha256 == digest:
                return False
        vector = self._embed_one(embedder, text)
        self._store.put_memory_embedding(node.node_id, embedder.model_id, node.revision, vector, digest)
        return True

    def reindex(self, nodes: Iterable[MemoryNodeRecord], embedder: Embedder) -> int:
        """Embed every node that is missing a current vector. Returns how many."""
        written = 0
        pending: list[MemoryNodeRecord] = []
        for node in nodes:
            if node.deleted_at is not None:
                continue
            text = _embedding_text(node)
            if not text:
                continue
            existing = self._store.get_memory_embedding(node.node_id, embedder.model_id)
            if existing is not None and existing.revision == node.revision and existing.content_sha256 == content_digest(text):
                continue
            pending.append(node)
        for start in range(0, len(pending), DEFAULT_BATCH_SIZE):
            batch = pending[start : start + DEFAULT_BATCH_SIZE]
            texts = [_embedding_text(node) for node in batch]
            vectors = embedder.embed(texts)
            if len(vectors) != len(batch):
                raise EmbeddingError("embedding provider returned a different number of vectors than inputs")
            for node, text, vector in zip(batch, texts, vectors):
                self._store.put_memory_embedding(node.node_id, embedder.model_id, node.revision, vector, content_digest(text))
                written += 1
        return written

    def search(self, query: str, embedder: Embedder, *, limit: int = 50) -> tuple[tuple[str, float], ...]:
        """The closest stored nodes to ``query``, best first.

        The whole vector set is read and scored in Python. Memory is a local
        note tree, not a corpus: a few thousand vectors score in milliseconds,
        and the alternative is a vector extension SQLite does not ship.
        """
        text = query.strip()
        if not text:
            return ()
        stored = self._store.list_memory_embeddings(model_id=embedder.model_id)
        if not stored:
            return ()
        query_vector = self._embed_one(embedder, text)
        scored: list[tuple[str, float]] = []
        for record in stored:
            score = cosine_similarity(query_vector, record.vector)
            if score > 0.0:
                scored.append((record.node_id, score))
        scored.sort(key=lambda item: (-item[1], item[0]))
        return tuple(scored[:limit])

    def forget(self, node_id: str, model_id: str | None = None) -> int:
        return self._store.delete_memory_embedding(node_id, model_id)

    @staticmethod
    def _embed_one(embedder: Embedder, text: str) -> list[float]:
        vectors = embedder.embed([text])
        if len(vectors) != 1 or not vectors[0]:
            raise EmbeddingError("embedding provider returned no vector for one input")
        return list(vectors[0])


def _embedding_text(node: MemoryNodeRecord) -> str:
    """What gets embedded: the path and the content, never the metadata."""
    if node.kind == "directory":
        return ""
    body = node.content.strip()
    if not body:
        return ""
    return f"{node.path}\n{body}"


def fuse_rankings(
    keyword: Sequence[MemoryNodeRecord],
    semantic: Sequence[tuple[MemoryNodeRecord, float]],
) -> list[MemoryNodeRecord]:
    """Reciprocal rank fusion of the keyword and semantic orderings.

    Fusing ranks rather than scores means the two lists do not have to be on the
    same scale: bm25 is unbounded and negative, cosine is bounded, and neither
    needs a weight chosen for it.
    """
    scores: dict[str, float] = {}
    nodes: dict[str, MemoryNodeRecord] = {}
    for rank, node in enumerate(keyword):
        nodes[node.node_id] = node
        scores[node.node_id] = scores.get(node.node_id, 0.0) + 1.0 / (RRF_K + rank + 1)
    for rank, (node, _score) in enumerate(semantic):
        nodes[node.node_id] = node
        scores[node.node_id] = scores.get(node.node_id, 0.0) + 1.0 / (RRF_K + rank + 1)
    ordered = sorted(scores, key=lambda node_id: (-scores[node_id], nodes[node_id].path))
    return [nodes[node_id] for node_id in ordered]


EmbedderFactory = Callable[[], Embedder | None]

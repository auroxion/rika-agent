"""Filesystem-like, consented global memory for Aira Desktop."""

from .models import MemoryCapture, MemoryRecall, MemoryTreeEntry
from .semantic import (
    EmbeddingConfig,
    EmbeddingError,
    Embedder,
    OpenAICompatibleEmbedder,
    SemanticIndex,
    cosine_similarity,
)
from .service import GlobalMemory, GlobalMemoryError, MemoryConsentError, MemoryScopeError

__all__ = [
    "Embedder",
    "EmbeddingConfig",
    "EmbeddingError",
    "GlobalMemory",
    "GlobalMemoryError",
    "MemoryCapture",
    "MemoryConsentError",
    "MemoryRecall",
    "MemoryScopeError",
    "MemoryTreeEntry",
    "OpenAICompatibleEmbedder",
    "SemanticIndex",
    "cosine_similarity",
]

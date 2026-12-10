"""Filesystem-like, consented global memory for Aira Desktop."""

from .models import MemoryCapture, MemoryRecall, MemoryTreeEntry
from .service import GlobalMemory, GlobalMemoryError, MemoryConsentError, MemoryScopeError

__all__ = [
    "GlobalMemory",
    "GlobalMemoryError",
    "MemoryCapture",
    "MemoryConsentError",
    "MemoryRecall",
    "MemoryScopeError",
    "MemoryTreeEntry",
]

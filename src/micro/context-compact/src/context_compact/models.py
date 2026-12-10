"""Typed compaction contracts."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class CompactionPolicy:
    """How aggressively context is compacted and what is preserved verbatim.

    ``recent_suffix_messages`` is the non-destructive guarantee: the newest
    messages are always kept verbatim, mirroring Agora's compact capsules.
    """

    max_context_tokens: int = 32_000
    recent_suffix_messages: int = 8
    reserve_response_tokens: int = 4_000
    min_kept_messages: int = 2


@dataclass(frozen=True, slots=True)
class CompactCapsule:
    """A verbatim excerpt preserved inside the compacted summary.

    ``text`` stores the exact source span so nothing inside the capsule is
    ever paraphrased by the summarizer boundary.
    """

    message_id: str
    role: str
    text: str
    start_offset: int
    end_offset: int


@dataclass(frozen=True, slots=True)
class CompactResult:
    """The outcome of one compaction projection over an ordered transcript."""

    kept_messages: tuple[dict[str, str], ...] = ()
    summary_text: str = ""
    capsules: tuple[CompactCapsule, ...] = ()
    dropped_message_ids: tuple[str, ...] = ()
    estimated_tokens_before: int = 0
    estimated_tokens_after: int = 0
    compacted: bool = False
    notes: tuple[str, ...] = field(default_factory=tuple)

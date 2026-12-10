"""Deterministic context projection with a verbatim recent suffix.

The compactor is intentionally local and deterministic: it never calls a
provider. The bridge may feed ``summary_text`` to a summarizer afterward, but
the dropped-message decision, the verbatim suffix, and the capsule extraction
are pure functions of the ordered transcript, so results are replayable and
testable without network access.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .models import CompactCapsule, CompactResult, CompactionPolicy

_CHARS_PER_TOKEN = 4  # conservative ASCII-heavy estimate; matched to Agora's rough budgeting


def estimate_tokens(text: str) -> int:
    """Estimate the token cost of one text span (>= 0)."""
    if not text:
        return 0
    return max(1, len(text) // _CHARS_PER_TOKEN)


def _message_tokens(message: Mapping[str, Any]) -> int:
    content = message.get("content")
    return estimate_tokens(content if isinstance(content, str) else "")


class ContextCompactor:
    """Project an ordered conversation transcript into a provider-ready context."""

    def __init__(self, policy: CompactionPolicy | None = None) -> None:
        self.policy = policy or CompactionPolicy()

    def compact(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        char_budget: int | None = None,
    ) -> CompactResult:
        """Return the kept suffix plus a structured summary of dropped history.

        ``messages`` are ``{"message_id", "role", "content"}`` mappings in
        conversation order. The newest ``recent_suffix_messages`` are always
        kept verbatim. Older messages are dropped only while the remaining
        prefix still exceeds the budget; every dropped message contributes a
        verbatim capsule excerpt so compacted context stays traceable.
        """
        policy = self.policy
        notes: list[str] = []
        if char_budget is not None and char_budget > 0:
            effective_budget = char_budget
        else:
            effective_budget = max(0, policy.max_context_tokens - policy.reserve_response_tokens) * _CHARS_PER_TOKEN

        ordered = [
            {
                "message_id": str(message.get("message_id", "")),
                "role": str(message.get("role", "")),
                "content": message.get("content") if isinstance(message.get("content"), str) else "",
            }
            for message in messages
        ]
        estimated_before = estimate_tokens("".join(message["content"] for message in ordered))

        suffix_count = min(policy.recent_suffix_messages, len(ordered))
        split = len(ordered) - suffix_count
        suffix = ordered[split:]
        prefix = ordered[:split]

        budget_for_prefix = effective_budget - sum(len(message["content"]) for message in suffix)
        kept_prefix: list[dict[str, str]] = []
        capsules: list[CompactCapsule] = []
        dropped: list[str] = []
        prefix_chars = 0
        for message in reversed(prefix):
            if prefix_chars + len(message["content"]) <= max(0, budget_for_prefix):
                kept_prefix.append(message)
                prefix_chars += len(message["content"])
                continue
            dropped.append(message["message_id"])
            capsules.append(self._capsule_for(message))
        kept_prefix.reverse()
        capsules.reverse()

        if not dropped:
            notes.append("context already fits the budget; nothing was compacted")
        else:
            notes.append(f"dropped {len(dropped)} older message(s) beyond the verbatim suffix")
        summary_text = self._summary_text(prefix, dropped, capsules)

        kept_messages = tuple(
            [{"message_id": message["message_id"], "role": message["role"], "content": message["content"]} for message in (*kept_prefix, *suffix)]
        )
        kept_chars = sum(len(message["content"]) for message in kept_messages)
        # The projection must never exceed the original context. Verbatim
        # capsules are the newest-first benefit; when a tiny budget drops a
        # huge prefix, shed the oldest capsules until the invariant holds.
        while capsules:
            after_chars = kept_chars + len(summary_text)
            if estimate_tokens("x" * after_chars) <= max(estimated_before, 1):
                break
            capsules.pop(0)
            summary_text = self._summary_text(prefix, dropped, capsules)
        after_chars = kept_chars + len(summary_text)
        estimated_after = estimate_tokens("x" * after_chars)
        if estimated_after > estimated_before and summary_text:
            # Degenerate corner (single gigantic message): keep a bounded head.
            allowed_chars = max(0, estimated_before * _CHARS_PER_TOKEN - kept_chars)
            summary_text = summary_text[:allowed_chars]
            estimated_after = estimate_tokens("x" * (kept_chars + len(summary_text)))
            notes.append("summary truncated to preserve the no-growth invariant")
        return CompactResult(
            kept_messages=kept_messages,
            summary_text=summary_text,
            capsules=tuple(capsules),
            dropped_message_ids=tuple(dropped),
            estimated_tokens_before=estimated_before,
            estimated_tokens_after=estimated_after,
            compacted=bool(dropped),
            notes=tuple(notes),
        )

    @staticmethod
    def _capsule_for(message: Mapping[str, Any]) -> CompactCapsule:
        """Extract one bounded verbatim excerpt: head, ellipsis marker, tail."""
        content = message.get("content") if isinstance(message.get("content"), str) else ""
        if len(content) <= 600:
            text = content
            start, end = 0, len(content)
        else:
            head, tail = content[:400], content[-160:]
            text = f"{head}\n…[verbatim excerpt continues]…\n{tail}"
            start, end = 0, len(content)
        return CompactCapsule(
            message_id=str(message.get("message_id", "")),
            role=str(message.get("role", "")),
            text=text,
            start_offset=start,
            end_offset=end,
        )

    @staticmethod
    def _summary_text(prefix: Sequence[Mapping[str, Any]], dropped: Sequence[str], capsules: Sequence[CompactCapsule]) -> str:
        if not dropped:
            return ""
        lines = [f"[compacted] {len(dropped)} earlier message(s) omitted; verbatim excerpts follow."]
        for capsule in capsules:
            lines.append(f"--- {capsule.role}: {capsule.message_id} ---")
            lines.append(capsule.text)
        return "\n".join(lines)

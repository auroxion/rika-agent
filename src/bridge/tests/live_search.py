#!/usr/bin/env python3
"""Live proof that search really finds what was said, and forgets what was deleted.

Search is the feature a person uses instead of scrolling: if it silently returns
nothing, the app looks empty and they start re-asking questions they already
answered. So this suite puts real turns into the real store through the chat
socket, then asks the route a window asks.

    python3 src/bridge/tests/live_search.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_process import Checks, boot, skip  # noqa: E402

MARKER = "marzipan"


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-search-") as bridge:
            status, payload = bridge.register_provider()
            check("a provider can be registered", status == 200, f"{status} {payload}"[:300])

            def new_conversation(title: str) -> str:
                status, payload = bridge.post("/api/conversations", {"title": title})
                return str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")

            def turn(chat_id: str, text: str) -> bool:
                """One real turn over the socket; a chat turn ends at message_complete."""
                frames = bridge.socket_frames([{"type": "message", "text": text, "chat_id": chat_id}])
                return any(str(frame.get("type") or "") in {"message_complete", "message_failed"} for frame in frames)

            def title_of(chat_id: str) -> str:
                status, payload = bridge.get("/api/conversations")
                conversations = payload.get("conversations", []) if isinstance(payload, dict) else []
                return next(
                    (str(item.get("title") or "") for item in conversations if str(item.get("id")) == chat_id),
                    "",
                )

            first = new_conversation("Shipment notes")
            second = new_conversation("Unrelated chat")
            check("two conversations can be created", bool(first) and bool(second), f"{first} {second}")

            check("a turn lands in the first conversation", turn(first, f"the {MARKER} shipment arrived on tuesday"), first)
            check("a turn lands in the second conversation", turn(second, "the weather was mild"), second)

            status, payload = bridge.get(f"/api/search?q={MARKER}")
            hits = payload.get("hits", []) if isinstance(payload, dict) else []
            check("a word from a turn is found", status == 200 and bool(hits), f"{status} {payload}"[:400])
            check(
                "every hit comes from the conversation that said it",
                bool(hits) and {hit.get("conversation_id") for hit in hits} == {first},
                str([(hit.get("conversation_id"), hit.get("role")) for hit in hits])[:300],
            )
            check(
                "a hit carries the conversation title",
                bool(hits) and hits[0].get("conversation_title") == "Shipment notes",
                str(hits[0])[:300] if hits else "",
            )
            check(
                "a hit carries a snippet with the match marked",
                bool(hits) and "[" in str(hits[0].get("snippet") or ""),
                str(hits[0].get("snippet") if hits else "")[:200],
            )
            check(
                "the user message is the role that matched",
                bool(hits) and hits[0].get("role") == "user",
                str(hits[0].get("role") if hits else ""),
            )

            status, payload = bridge.get(f"/api/search?q=harness")
            answer_hits = payload.get("hits", []) if isinstance(payload, dict) else []
            check(
                "a word from the assistant answer is found too",
                status == 200 and any(hit.get("role") == "assistant" for hit in answer_hits),
                f"{status} {str(answer_hits)[:300]}",
            )

            status, payload = bridge.get(f"/api/search?q={MARKER}&conversation_id={first}")
            scoped = payload.get("hits", []) if isinstance(payload, dict) else []
            check("search can be scoped to one conversation", status == 200 and bool(scoped), f"{status} {len(scoped)}")
            status, payload = bridge.get(f"/api/search?q={MARKER}&conversation_id={second}")
            scoped_other = payload.get("hits", []) if isinstance(payload, dict) else []
            check(
                "scoping to another conversation finds nothing",
                status == 200 and not scoped_other,
                f"{status} {scoped_other}"[:300],
            )

            status, payload = bridge.get("/api/search?q=&")
            check("an empty query is refused, not answered with everything", status == 400, f"{status} {payload}"[:200])
            status, payload = bridge.get(f"/api/search?q={'x' * 201}")
            check("an over-long query is refused", status == 400, f"{status} {payload}"[:200])

            status, payload = bridge.get(f"/api/search?q={MARKER}&limit=1")
            limited = payload.get("hits", []) if isinstance(payload, dict) else []
            check("the limit is honoured", status == 200 and len(limited) <= 1, f"{status} {len(limited)}")

            # --- a generated title may improve a placeholder, never a name a
            # person typed, which is the bug this check was written for.
            kept = title_of(first)
            check("a title a person chose survives the first reply", kept == "Shipment notes", kept)

            placeholder = new_conversation("New chat")
            turn(placeholder, "plan a weekend in lisbon")
            # Naming runs after the reply, so give it a moment before judging it.
            renamed = "New chat"
            for _ in range(50):
                renamed = title_of(placeholder)
                if renamed and renamed != "New chat":
                    break
                time.sleep(0.2)
            check(
                "a placeholder title is still improved by automatic naming",
                renamed != "New chat" and bool(renamed),
                renamed,
            )

            status, payload = bridge.delete(f"/api/conversations/{first}")
            check("the conversation can be deleted", status == 200, f"{status} {payload}"[:200])
            status, payload = bridge.get(f"/api/search?q={MARKER}")
            after = payload.get("hits", []) if isinstance(payload, dict) else []
            check(
                "deleting a conversation takes its messages out of search",
                status == 200 and not after,
                f"{status} {after}"[:300],
            )
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
